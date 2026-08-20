# gmail_utils.py
"""
Python port of utils/gmail.js.

Instead of reading hrcredentials.json + a GMAIL_TOKEN env var from disk, we
read the equivalent values out of st.secrets["gmail"]:
    client_id, client_secret, refresh_token

The refresh_token was already generated once (it's the same value that was
sitting in your old .env's GMAIL_TOKEN JSON, under the "refresh_token" key).
Because it's a refresh token, this app can silently mint new short-lived
access tokens forever without ever showing a login screen again — as long as
the refresh token itself doesn't get revoked. See the deployment guide for
how to regenerate it if that ever happens.
"""

import base64
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import streamlit as st
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
]

TOKEN_URI = "https://oauth2.googleapis.com/token"


@st.cache_resource(show_spinner=False)
def get_gmail_service():
    """
    Build an authorized Gmail API client from the refresh token in secrets.
    Cached so we don't re-authorize on every Streamlit rerun; the underlying
    Credentials object refreshes its own access token as needed.
    """
    gmail_secrets = st.secrets["gmail"]
    creds = Credentials(
        token=None,
        refresh_token=gmail_secrets["refresh_token"],
        client_id=gmail_secrets["client_id"],
        client_secret=gmail_secrets["client_secret"],
        token_uri=TOKEN_URI,
        scopes=SCOPES,
    )
    creds.refresh(Request())
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def list_messages(service, query):
    res = service.users().messages().list(userId="me", q=query).execute()
    return res.get("messages", [])


def get_message(service, msg_id):
    return (
        service.users()
        .messages()
        .get(userId="me", id=msg_id, format="full")
        .execute()
    )


def list_thread_messages(service, thread_id):
    res = service.users().threads().get(userId="me", id=thread_id).execute()
    return res.get("messages", [])


def build_raw_email(to, cc, bcc, subject, html_body, attachment_bytes=None,
                     attachment_name="report.xlsx"):
    """
    Builds a base64url-encoded RFC 2822 MIME message ready to hand to the
    Gmail API's messages.send, equivalent to makeRawEmail() in gmail.js.
    attachment_bytes, if given, is attached as an .xlsx file.
    """
    msg = MIMEMultipart("mixed")
    msg["To"] = to
    if cc:
        msg["Cc"] = cc
    if bcc:
        msg["Bcc"] = bcc
    msg["Subject"] = subject

    msg.attach(MIMEText(html_body, "html"))

    if attachment_bytes:
        part = MIMEBase(
            "application",
            "vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        part.set_payload(attachment_bytes)
        encoders.encode_base64(part)
        part.add_header(
            "Content-Disposition", f'attachment; filename="{attachment_name}"'
        )
        msg.attach(part)

    raw_bytes = msg.as_bytes()
    return base64.urlsafe_b64encode(raw_bytes).decode("utf-8")


def send_email(service, raw):
    return (
        service.users()
        .messages()
        .send(userId="me", body={"raw": raw})
        .execute()
    )
