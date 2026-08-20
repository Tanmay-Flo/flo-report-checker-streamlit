# streamlit_app.py
"""
Flo Report Checker — Streamlit port of the original Node/Express/MongoDB app.

Tabs:
  - "Run Check"                     -> equivalent of public/index.html main table + Run button
  - "Configure Senders & Checkers"  -> equivalent of the Configure modal (add/edit/delete)

Data storage: a Google Sheet (via sheets_utils.py) instead of MongoDB.
Email: Gmail API with a long-lived OAuth refresh token (via gmail_utils.py),
       same approach as the original utils/gmail.js.

Performance note: st.tabs() does not skip a tab's code just because you
aren't looking at it — both tabs' bodies run on every rerun regardless.
That's fine as long as neither tab does something expensive on every
rerun. The two things that made the very first version slow were (1)
uncached Google Sheets API calls on every rerun (fixed in sheets_utils.py
via st.cache_resource / st.cache_data) and (2) building one st.expander +
st.form per sender (~10 widgets each) for the Configure tab, which does
not scale past a couple dozen entries. Configure below only ever renders
ONE such form at a time — either the "Add" form or whichever single
existing entry is selected for editing — plus a lightweight read-only
overview table, so tab count stays cheap regardless of how many senders
you have.
"""

from datetime import date, timedelta

import pandas as pd
import streamlit as st

import gmail_utils
import report_utils
import sheets_utils

st.set_page_config(page_title="Flo Report Checker", page_icon="📧", layout="wide")

st.title("📧 Flo Report Checker")

tab_run, tab_config = st.tabs(["📋 Run Check", "⚙️ Configure Senders & Checkers"])


def freq_label(s):
    if s["frequency"] == "Weekly":
        return f"Weekly ({', '.join(s['dayOfWeek'])})"
    if s["frequency"] == "Monthly":
        return f"Monthly ({', '.join(str(d) for d in s['dayOfMonth'])})"
    return s["frequency"]


# =============================================================================
# TAB 1 — Run Check  (equivalent of index.html + the top half of script.js)
# =============================================================================
with tab_run:
    try:
        senders = sheets_utils.get_all_senders()
    except Exception as e:
        st.error(f"Could not load senders from Google Sheets: {e}")
        senders = []

    if not senders:
        st.info("No senders configured yet. Go to the **Configure** tab to add one.")
    else:
        col_date, col_btn1, col_btn2 = st.columns([2, 1, 1])
        with col_date:
            report_date = st.date_input(
                "Report Date", value=date.today() - timedelta(days=1)
            )
        with col_btn1:
            st.write("")
            select_all = st.button("Select All", width="stretch")
        with col_btn2:
            st.write("")
            deselect_all = st.button("Deselect All", width="stretch")

        if "selected_ids" not in st.session_state:
            st.session_state.selected_ids = set()

        if select_all:
            st.session_state.selected_ids = {s["id"] for s in senders}
        if deselect_all:
            st.session_state.selected_ids = set()

        table_df = pd.DataFrame(
            [
                {
                    "id": s["id"],
                    "Select": s["id"] in st.session_state.selected_ids,
                    "Report Code": s["reportCode"],
                    "Department": s["department"],
                    "Sender's Name": s["name"],
                    "Sender's Email": s["email"],
                    "Checker's Name": s["checkerName"],
                    "Checker's Email": s["checkerEmail"],
                    "Frequency": freq_label(s),
                    "Report Name": s["reportName"],
                }
                for s in senders
            ]
        )

        edited_df = st.data_editor(
            table_df,
            column_order=[
                "Select",
                "Report Code",
                "Department",
                "Sender's Name",
                "Sender's Email",
                "Checker's Name",
                "Checker's Email",
                "Frequency",
                "Report Name",
            ],
            column_config={"Select": st.column_config.CheckboxColumn("Select")},
            disabled=[
                "Report Code",
                "Department",
                "Sender's Name",
                "Sender's Email",
                "Checker's Name",
                "Checker's Email",
                "Frequency",
                "Report Name",
            ],
            hide_index=True,
            width="stretch",
            key="senders_editor",
        )

        st.session_state.selected_ids = set(edited_df.loc[edited_df["Select"], "id"])

        run_clicked = st.button("🚀 Run Check and Send Email", type="primary")

        if run_clicked:
            selected = [s for s in senders if s["id"] in st.session_state.selected_ids]
            if not selected:
                st.warning("Select at least one sender.")
            else:
                date_str = report_date.strftime("%Y-%m-%d")
                progress_bar = st.progress(0.0, text="Starting…")

                def _progress(done, total, s):
                    progress_bar.progress(
                        done / total, text=f"Checking {s['name']} ({done}/{total})…"
                    )

                try:
                    service = gmail_utils.get_gmail_service()
                    results = report_utils.run_check(
                        date_str, selected, service, progress_callback=_progress
                    )
                    progress_bar.progress(1.0, text="Building report…")

                    if not results:
                        st.info(
                            "None of the selected senders were due to send a report "
                            "on this date, based on their frequency settings."
                        )
                    else:
                        excel_bytes = report_utils.build_excel_bytes(results)
                        html_body = report_utils.build_email_html(results, date_str)
                        subject = report_utils.build_subject(date_str)

                        raw = gmail_utils.build_raw_email(
                            to=st.secrets.get("REPORT_TO", ""),
                            cc=st.secrets.get("REPORT_CC", ""),
                            bcc=st.secrets.get("REPORT_BCC", ""),
                            subject=subject,
                            html_body=html_body,
                            attachment_bytes=excel_bytes,
                            attachment_name=f"report-{date_str}.xlsx",
                        )
                        gmail_utils.send_email(service, raw)

                        progress_bar.progress(1.0, text="Done")
                        st.success("Done ✅ Report emailed.")
                        st.dataframe(
                            pd.DataFrame(results), width="stretch", hide_index=True
                        )
                        st.download_button(
                            "⬇️ Download Excel Report",
                            data=excel_bytes,
                            file_name=f"report-{date_str}.xlsx",
                            mime=(
                                "application/vnd.openxmlformats-officedocument"
                                ".spreadsheetml.sheet"
                            ),
                        )
                except Exception as e:
                    st.error(f"Error: {e}")


# =============================================================================
# Shared add/edit form — used by BOTH "Add New Entry" and "Edit Existing
# Entry" below. Deliberately built from plain widgets (not st.form), because
# the Frequency dropdown needs to immediately show/hide the Days of Week /
# Days of Month multiselect the instant it changes — widgets inside an
# st.form don't trigger a rerun until the form is submitted, so the
# show/hide would lag a click behind. Since this renders at most once per
# tab (never once per sender), that extra reactivity costs nothing.
# =============================================================================
def _entry_form(mode, sender=None):
    prefix = f"{mode}_{sender['id']}" if sender else "add_new"

    c1, c2, c3 = st.columns(3)
    report_code = c1.text_input(
        "Report Code", value=sender["reportCode"] if sender else "", key=f"{prefix}_rc"
    )
    department = c2.text_input(
        "Department", value=sender["department"] if sender else "", key=f"{prefix}_dept"
    )
    report_name = c3.text_input(
        "Report Name", value=sender["reportName"] if sender else "", key=f"{prefix}_rn"
    )

    c4, c5 = st.columns(2)
    name = c4.text_input(
        "Sender's Name", value=sender["name"] if sender else "", key=f"{prefix}_name"
    )
    email = c5.text_input(
        "Sender's Email", value=sender["email"] if sender else "", key=f"{prefix}_email"
    )

    c6, c7 = st.columns(2)
    checker_name = c6.text_input(
        "Checker's Name", value=sender["checkerName"] if sender else "", key=f"{prefix}_cn"
    )
    checker_email = c7.text_input(
        "Checker's Email", value=sender["checkerEmail"] if sender else "", key=f"{prefix}_ce"
    )

    freq_options = sheets_utils.VALID_FREQUENCIES
    default_freq_index = freq_options.index(sender["frequency"]) if sender else 0
    frequency = st.selectbox(
        "Frequency", freq_options, index=default_freq_index, key=f"{prefix}_freq"
    )

    # Only show the relevant day-picker for the currently selected frequency
    # (and none at all for Daily) — same behavior as the original app's
    # toggleDropdowns(). Whatever isn't shown is saved as an empty list.
    dow, dom = [], []
    if frequency == "Weekly":
        dow = st.multiselect(
            "Days of Week",
            sheets_utils.VALID_DAYS_OF_WEEK,
            default=sender["dayOfWeek"] if sender else [],
            key=f"{prefix}_dow",
        )
    elif frequency == "Monthly":
        dom = st.multiselect(
            "Days of Month",
            list(range(1, 32)),
            default=sender["dayOfMonth"] if sender else [],
            key=f"{prefix}_dom",
        )

    data = {
        "department": department,
        "reportName": report_name,
        "name": name,
        "email": email,
        "checkerName": checker_name,
        "checkerEmail": checker_email,
        "frequency": frequency,
        "dayOfWeek": dow,
        "dayOfMonth": dom,
        "reportCode": report_code,
    }

    if mode == "add":
        if st.button("➕ Create Entry", key=f"{prefix}_submit", type="primary"):
            try:
                new_id = sheets_utils.add_sender(data)
                st.success(f"Entry created (id: {new_id}).")
                st.rerun()
            except ValueError as e:
                st.warning(str(e))
            except Exception as e:
                st.error(f"Error creating entry: {e}")
    else:
        col_save, col_del = st.columns(2)
        if col_save.button("💾 Save Changes", key=f"{prefix}_save", type="primary"):
            try:
                sheets_utils.update_sender(sender["id"], data)
                st.success("Saved.")
                st.rerun()
            except ValueError as e:
                st.warning(str(e))
            except Exception as e:
                st.error(f"Error saving: {e}")
        if col_del.button("🗑️ Delete this entry", key=f"{prefix}_delete"):
            sheets_utils.delete_sender(sender["id"])
            st.success("Deleted.")
            st.rerun()


# =============================================================================
# TAB 2 — Configure Senders & Checkers (equivalent of the Configure modal)
# =============================================================================
with tab_config:
    try:
        senders_cfg = sheets_utils.get_all_senders()
    except Exception as e:
        st.error(f"Could not load senders: {e}")
        senders_cfg = []

    st.subheader("All Entries")
    if not senders_cfg:
        st.caption("No entries yet — add one below.")
    else:
        overview_df = pd.DataFrame(
            [
                {
                    "Report Code": s["reportCode"],
                    "Department": s["department"],
                    "Report Name": s["reportName"],
                    "Sender's Name": s["name"],
                    "Sender's Email": s["email"],
                    "Checker's Name": s["checkerName"],
                    "Checker's Email": s["checkerEmail"],
                    "Frequency": freq_label(s),
                }
                for s in senders_cfg
            ]
        )
        st.dataframe(overview_df, width="stretch", hide_index=True)

    st.divider()
    st.subheader("Add New Entry")
    _entry_form(mode="add")

    st.divider()
    st.subheader("Edit / Delete an Existing Entry")
    if not senders_cfg:
        st.caption("No entries to edit yet.")
    else:
        options = {
            s["id"]: f"{s['reportCode']} — {s['department']} · {s['name']} · {s['reportName']}"
            for s in senders_cfg
        }
        selected_id = st.selectbox(
            "Choose an entry",
            options=list(options.keys()),
            format_func=lambda i: options[i],
            key="edit_select",
        )
        selected_sender = next(s for s in senders_cfg if s["id"] == selected_id)
        _entry_form(mode="edit", sender=selected_sender)
