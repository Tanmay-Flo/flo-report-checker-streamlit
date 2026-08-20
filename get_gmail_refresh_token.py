"""
get_gmail_refresh_token.py
===========================
One-time helper — run this ONLY on your own laptop (not in Streamlit Cloud)
if you ever need to (re)generate a Gmail refresh token, e.g. because the old
one got revoked, or you're setting this up for the first time and skipped
the original Node app's auth flow.

You should NOT need this if you already have a working GMAIL_TOKEN from the
old .env file — just pull the "refresh_token" field out of that JSON and put
it straight into secrets.toml (see DEPLOYMENT_GUIDE.md, Part C).

Usage:
    1. pip install google-auth-oauthlib
    2. Put your hrcredentials.json (the OAuth "installed app" client secret
       file from Google Cloud Console) in this same folder.
    3. python get_gmail_refresh_token.py
    4. A browser window opens -> sign in with the Gmail account that should
       send/read the report emails -> approve.
    5. The script prints a refresh_token. Copy it into secrets.toml under
       [gmail] refresh_token = "...".
"""

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
]

if __name__ == "__main__":
    flow = InstalledAppFlow.from_client_secrets_file("hrcredentials.json", SCOPES)
    creds = flow.run_local_server(port=0)
    print("\n\n===== COPY THESE INTO secrets.toml under [gmail] =====")
    print(f'client_id     = "{creds.client_id}"')
    print(f'client_secret = "{creds.client_secret}"')
    print(f'refresh_token = "{creds.refresh_token}"')
    print("========================================================\n")
