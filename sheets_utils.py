# sheets_utils.py
"""
Replaces models/Sender.js + routes/senders.js (MongoDB) with a Google Sheet
acting as the "Senders" database.

The target spreadsheet (identified by st.secrets["SHEET_ID"]) must have a
worksheet/tab named "Senders". If it doesn't exist yet, it will be created
automatically the first time this app talks to the sheet, with the correct
header row.

Sheet columns (row 1 = header, must match exactly):
    id | department | reportName | name | email | checkerName | checkerEmail |
    frequency | dayOfWeek | dayOfMonth | reportCode

dayOfWeek  -> comma-separated string, e.g. "Monday, Wednesday, Friday"
dayOfMonth -> comma-separated string, e.g. "1, 15, 28"
id         -> a UUID we generate ourselves (Mongo used to generate _id for us)
"""

import uuid

import gspread
import streamlit as st
from google.oauth2.service_account import Credentials

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

WORKSHEET_NAME = "Senders"

HEADERS = [
    "id",
    "department",
    "reportName",
    "name",
    "email",
    "checkerName",
    "checkerEmail",
    "frequency",
    "dayOfWeek",
    "dayOfMonth",
    "reportCode",
]

VALID_FREQUENCIES = ["Daily", "Weekly", "Monthly"]
VALID_DAYS_OF_WEEK = [
    "Sunday",
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
]


@st.cache_resource(show_spinner=False)
def _get_client():
    """
    Cached across reruns within the same session (and across sessions, since
    st.cache_resource is process-wide) so we don't re-authenticate on every
    Streamlit rerun.
    """
    creds_dict = dict(st.secrets["gcp_service_account"])
    creds = Credentials.from_service_account_info(creds_dict, scopes=SCOPES)
    return gspread.authorize(creds)


@st.cache_resource(show_spinner=False)
def _get_worksheet():
    """
    Cached for the life of the process. Without this, every single call to
    get_all_senders()/add_sender()/etc. re-opened the spreadsheet by ID,
    looked up the "Senders" tab by name, and re-validated the header row —
    three extra round trips to the Sheets API on top of the actual data
    read/write. Streamlit reruns the whole script on every widget
    interaction, so those extra round trips were happening dozens of times
    per minute of normal use. The Worksheet handle itself doesn't go stale
    when row data changes, so it's safe to cache indefinitely.
    """
    client = _get_client()
    sheet_id = st.secrets["SHEET_ID"]
    sh = client.open_by_key(sheet_id)
    try:
        ws = sh.worksheet(WORKSHEET_NAME)
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title=WORKSHEET_NAME, rows=1000, cols=len(HEADERS))
        ws.append_row(HEADERS)
        return ws

    # Make sure the header row is present/correct even on a pre-existing sheet.
    first_row = ws.row_values(1)
    if first_row != HEADERS:
        if not first_row:
            ws.append_row(HEADERS)
        # If headers exist but differ, we leave the sheet alone rather than
        # risk clobbering real data — surface a clear error instead.
        elif [h.strip() for h in first_row] != HEADERS:
            raise ValueError(
                "The 'Senders' worksheet header row does not match the "
                f"expected columns.\nExpected: {HEADERS}\nFound:    {first_row}\n"
                "Fix the header row in Google Sheets (see deployment guide) "
                "before continuing."
            )
    return ws


def _parse_day_of_week(raw):
    return [d.strip() for d in str(raw or "").split(",") if d.strip()]


def _parse_day_of_month(raw):
    out = []
    for part in str(raw or "").split(","):
        part = part.strip()
        if part.isdigit():
            out.append(int(part))
    return out


def _row_from_record(record):
    record["dayOfWeek"] = _parse_day_of_week(record.get("dayOfWeek"))
    record["dayOfMonth"] = _parse_day_of_month(record.get("dayOfMonth"))
    return record


@st.cache_data(ttl=20, show_spinner=False)
def get_all_senders():
    """
    Equivalent of GET /api/senders — returns a list of dicts.

    Cached for 20 seconds: this function used to run a fresh Sheets API read
    on *every* Streamlit rerun (i.e. every checkbox click, every date change,
    every tab switch) and it was called twice per rerun (once from the Run
    Check tab, once from Configure). Caching means a burst of UI interaction
    reuses one read instead of firing a network round trip each time.
    Anything that mutates the sheet (add/update/delete/bulk-replace) calls
    get_all_senders.clear() right after writing, so edits still show up
    immediately instead of waiting out the TTL.
    """
    ws = _get_worksheet()
    records = ws.get_all_records()
    return [_row_from_record(dict(r)) for r in records]


def _validate(data):
    required = [
        "department",
        "reportName",
        "name",
        "email",
        "checkerName",
        "checkerEmail",
        "frequency",
        "reportCode",
    ]
    missing = [f for f in required if not str(data.get(f, "")).strip()]
    if missing:
        raise ValueError(f"Missing required field(s): {', '.join(missing)}")
    if data["frequency"] not in VALID_FREQUENCIES:
        raise ValueError(f"frequency must be one of {VALID_FREQUENCIES}")
    for d in data.get("dayOfWeek", []):
        if d not in VALID_DAYS_OF_WEEK:
            raise ValueError(f"Invalid day of week: {d}")
    for d in data.get("dayOfMonth", []):
        if not (1 <= int(d) <= 31):
            raise ValueError(f"Invalid day of month: {d}")


def _to_row(sender_id, data):
    return [
        sender_id,
        data["department"].strip(),
        data["reportName"].strip(),
        data["name"].strip(),
        data["email"].strip(),
        data["checkerName"].strip(),
        data["checkerEmail"].strip(),
        data["frequency"],
        ", ".join(data.get("dayOfWeek", [])),
        ", ".join(str(d) for d in data.get("dayOfMonth", [])),
        data["reportCode"].strip(),
    ]


def add_sender(data):
    """Equivalent of POST /api/senders. Returns the new sender's id."""
    _validate(data)
    ws = _get_worksheet()
    new_id = str(uuid.uuid4())
    ws.append_row(_to_row(new_id, data), value_input_option="USER_ENTERED")
    get_all_senders.clear()
    return new_id


def update_sender(sender_id, data):
    """Equivalent of PUT /api/senders/:id. Returns True if a row was updated."""
    _validate(data)
    ws = _get_worksheet()
    all_values = ws.get_all_values()
    header = all_values[0]
    id_col = header.index("id")
    for i, row in enumerate(all_values[1:], start=2):
        if len(row) > id_col and row[id_col] == sender_id:
            new_row = _to_row(sender_id, data)
            last_col_letter = gspread.utils.rowcol_to_a1(1, len(HEADERS))[0:-1]
            ws.update(f"A{i}:{last_col_letter}{i}", [new_row], value_input_option="USER_ENTERED")
            get_all_senders.clear()
            return True
    return False


def delete_sender(sender_id):
    """Equivalent of DELETE /api/senders/:id. Returns True if a row was deleted."""
    ws = _get_worksheet()
    all_values = ws.get_all_values()
    header = all_values[0]
    id_col = header.index("id")
    for i, row in enumerate(all_values[1:], start=2):
        if len(row) > id_col and row[id_col] == sender_id:
            ws.delete_rows(i)
            get_all_senders.clear()
            return True
    return False


def replace_all_senders(rows):
    """
    Bulk-overwrite every data row in the Senders sheet in exactly two API
    calls, regardless of how many rows changed. Used by the Configure tab's
    bulk data editor instead of issuing one add/update/delete call per
    changed row (which, one row at a time, is what made editing 100+ entries
    slow).

    `rows` is a list of dicts shaped like get_all_senders() returns
    (dayOfWeek/dayOfMonth as lists, not comma strings). Rows missing an
    "id" (i.e. new rows added in the editor) get a fresh UUID.
    Returns the number of rows written.
    """
    ws = _get_worksheet()

    out_rows = []
    for r in rows:
        # Skip fully-blank rows (e.g. an empty row left over from the
        # data_editor's "add row" affordance that the user didn't fill in).
        if not str(r.get("department", "")).strip() and not str(r.get("name", "")).strip():
            continue
        _validate(r)
        rid = str(r.get("id") or "").strip() or str(uuid.uuid4())
        out_rows.append(_to_row(rid, r))

    # Clear existing data rows (values only, formatting untouched), then
    # write the fresh set in one shot. Two API calls total, independent of
    # row count.
    ws.batch_clear(["A2:K20000"])
    if out_rows:
        ws.update("A2", out_rows, value_input_option="USER_ENTERED")

    get_all_senders.clear()
    return len(out_rows)
