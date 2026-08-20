# report_utils.py
"""
Python port of routes/runCheck.js: frequency filtering, Gmail subject-search
based "was the report sent / acknowledged" check, Excel report building, and
HTML email body building.
"""

import io
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

import gmail_utils

WEEKDAY_NAMES = [
    "Sunday",
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
]

GREEN = "#2E7D32"
RED = "#C62828"


def _js_weekday_name(dt):
    """
    JS Date.getDay(): Sunday=0 ... Saturday=6
    Python datetime.weekday(): Monday=0 ... Sunday=6
    Convert so both languages agree on which weekday a date falls on.
    """
    js_day = (dt.weekday() + 1) % 7
    return WEEKDAY_NAMES[js_day]


def build_subject_date_tokens(dt):
    d, m, yyyy = dt.day, dt.month, dt.year
    dd, mm = f"{d:02d}", f"{m:02d}"
    mon_short = dt.strftime("%b")  # e.g. "Jan"
    mon_long = dt.strftime("%B")  # e.g. "January"

    return [
        f"{dd}/{mm}/{yyyy}",
        f"{d}/{m}/{yyyy}",
        f"{dd}-{mm}-{yyyy}",
        f"{d}-{m}-{yyyy}",
        f"{dd} {mon_short} {yyyy}",
        f"{d} {mon_short} {yyyy}",
        f"{dd} {mon_long} {yyyy}",
        f"{d} {mon_long} {yyyy}",
        f"{dd}-{mon_short}-{yyyy}",
        f"{d}-{mon_short}-{yyyy}",
    ]


def build_gmail_subject_or(tokens):
    esc = lambda s: s.replace('"', '\\"')
    return " OR ".join(f'subject:"{esc(t)}"' for t in tokens)


def run_check(date_str, senders, service, progress_callback=None):
    """
    senders: list of sender dicts (as returned by sheets_utils.get_all_senders,
             already filtered down to the ones the user selected/checked).
    service: an authorized Gmail API client (see gmail_utils.get_gmail_service).
    progress_callback: optional fn(done_count, total_count, sender_dict) for
                        a Streamlit progress bar.

    Returns a list of result dicts, one per sender that was due to send a
    report on `date_str` according to its frequency/day settings.
    """
    dt = datetime.strptime(date_str, "%Y-%m-%d")
    weekday_name = _js_weekday_name(dt)

    results = []
    total = len(senders)
    for i, s in enumerate(senders, start=1):
        ok = False
        if s["frequency"] == "Daily" and weekday_name != "Sunday":
            ok = True
        if s["frequency"] == "Weekly" and weekday_name in s.get("dayOfWeek", []):
            ok = True
        if s["frequency"] == "Monthly" and dt.day in s.get("dayOfMonth", []):
            ok = True

        if ok:
            tokens = build_subject_date_tokens(dt)
            date_or = build_gmail_subject_or(tokens)
            query = f'from:{s["email"]} subject:{s["reportCode"]} ({date_or})'

            msgs = gmail_utils.list_messages(service, query)
            sent = len(msgs) > 0
            ack = False

            if sent:
                thread_id = msgs[0]["threadId"]
                thread_msgs = gmail_utils.list_thread_messages(service, thread_id)
                for m in thread_msgs:
                    full = gmail_utils.get_message(service, m["id"])
                    headers = full.get("payload", {}).get("headers", []) or []
                    from_header = next(
                        (h["value"] for h in headers if h.get("name") == "From"), ""
                    )
                    # If the checker replied anywhere in the thread, treat it
                    # as acknowledged (same logic as the current runCheck.js).
                    if s["checkerEmail"] in from_header:
                        ack = True
                        break

            results.append(
                {
                    "department": s["department"],
                    "name": s["name"],
                    "reportName": s["reportName"],
                    "date": date_str,
                    "reportSent": "Yes" if sent else "No",
                    "checkerName": s["checkerName"],
                    "acknowledged": "Yes" if ack else "No",
                }
            )

        if progress_callback:
            progress_callback(i, total, s)

    return results


def build_excel_bytes(results):
    """Equivalent of the ExcelJS block in runCheck.js. Returns raw .xlsx bytes."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Report"

    columns = [
        ("Department", "department", 20),
        ("Name", "name", 25),
        ("Report Name", "reportName", 25),
        ("Date", "date", 15),
        ("Report Sent?", "reportSent", 15),
        ("Checker Name", "checkerName", 25),
        ("Report Acknowledged?", "acknowledged", 20),
    ]

    for col_idx, (header, _, width) in enumerate(columns, start=1):
        cell = ws.cell(row=1, column=col_idx, value=header)
        cell.font = Font(bold=True)
        ws.column_dimensions[get_column_letter(col_idx)].width = width

    for row_idx, r in enumerate(results, start=2):
        for col_idx, (_, key, _) in enumerate(columns, start=1):
            ws.cell(row=row_idx, column=col_idx, value=r.get(key, ""))

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_email_html(results, date_str):
    """Equivalent of the HTML table + summary counts block in runCheck.js."""
    groups = {}
    for row in results:
        groups.setdefault(row["department"], []).append(row)
    depts = sorted(groups.keys())

    table_rows = []
    for dept in depts:
        rows = groups[dept]
        rowspan = len(rows)
        for idx, r in enumerate(rows):
            sent_color = GREEN if r["reportSent"] == "Yes" else RED
            ack_color = GREEN if r["acknowledged"] == "Yes" else RED
            dept_cell = f'<td rowspan="{rowspan}">{dept}</td>' if idx == 0 else ""
            table_rows.append(
                f"""<tr>
                  {dept_cell}
                  <td>{r['name']}</td>
                  <td>{r['reportName']}</td>
                  <td>{r['date']}</td>
                  <td bgcolor="{sent_color}" style="background-color:{sent_color};color:#ffffff;font-weight:bold;">{r['reportSent']}</td>
                  <td>{r['checkerName']}</td>
                  <td bgcolor="{ack_color}" style="background-color:{ack_color};color:#ffffff;font-weight:bold;">{r['acknowledged']}</td>
                </tr>"""
            )

    table = f"""
      <table border="1" cellpadding="5" style="
        border-collapse: collapse;
        width: 100%;
        text-align: center;
        word-break: keep-all;
        white-space: normal;
      ">
        <tr>
          <th style="width:15%;">Department</th>
          <th style="width:15%;">Name</th>
          <th style="width:20%;">Report Name</th>
          <th style="width:10%;">Date</th>
          <th style="width:10%;">Report Sent?</th>
          <th style="width:15%;">Checker Name</th>
          <th style="width:15%;">Report Acknowledged?</th>
        </tr>
        {''.join(table_rows)}
      </table>"""

    not_received = sum(1 for r in results if r["reportSent"] == "No")
    not_ack = sum(1 for r in results if r["acknowledged"] == "No")

    body = f"""
      <p>Dear All,</p>
      <p>Please find below the reporting wise details as on {date_str}.</p>
      <p>Checkers - Please check the reports and start sharing acknowledgement on the same email thread.</p>
      <p>{not_received} reports not received.</p>
      <p>{not_ack} reports not acknowledged.</p>
      {table}
    """
    return body


def build_subject(date_str):
    return f"Reporting wise details as on {date_str}"
