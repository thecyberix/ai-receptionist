"""Authorize this computer to book appointments on Google Calendar.

1. In Google Cloud, enable the Google Calendar API.
2. Create an OAuth client of type Desktop app and download the JSON.
3. Save that file here as credentials.json.
4. Run:
       .\\.venv\\Scripts\\python.exe prod\\calendar_setup.py
   Sign in with the Google account whose calendar should receive reservations.
5. Check the connection:
       .\\.venv\\Scripts\\python.exe prod\\calendar_setup.py --check
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from prod.google_calendar import SCOPES, calendar_id, credentials_path, token_path

load_dotenv(HERE / ".env.local")
load_dotenv(HERE / ".env")


def authorize() -> Credentials:
    creds = None
    path = token_path()
    if path.is_file():
        creds = Credentials.from_authorized_user_file(str(path), SCOPES)
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
    else:
        secrets = credentials_path()
        if not secrets.is_file():
            raise SystemExit(
                f"Missing {secrets.name}. Download a Desktop OAuth client JSON "
                "from Google Cloud and save it with that name."
            )
        flow = InstalledAppFlow.from_client_secrets_file(str(secrets), SCOPES)
        creds = flow.run_local_server(port=0, prompt="consent", access_type="offline")
    path.write_text(creds.to_json(), encoding="utf-8")
    return creds


def check() -> None:
    creds = authorize()
    service = build("calendar", "v3", credentials=creds, cache_discovery=False)
    target = calendar_id()
    # Confirms the signed-in account can read events on the target calendar.
    # Does not print event titles or patient details.
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    service.events().list(
        calendarId=target,
        timeMin=now.isoformat(),
        timeMax=(now + timedelta(days=1)).isoformat(),
        singleEvents=True,
        maxResults=1,
    ).execute()
    print(f"Google Calendar is connected. Bookings will use calendar: {target}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Connect Google Calendar")
    parser.add_argument("--check", action="store_true", help="Verify the saved login")
    args = parser.parse_args()
    if args.check:
        check()
        return
    authorize()
    print(f"Saved Google Calendar login to {token_path().name}")
    print("Run with --check to confirm the calendar can be read.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(1) from exc
