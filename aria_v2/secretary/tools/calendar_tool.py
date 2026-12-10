"""Calendar. Uses Google Calendar if `python main.py --auth-google` has been run, else a local
calendar kept in SQLite (still fully usable, just not synced anywhere)."""
import asyncio
from datetime import datetime, timedelta, timezone

import config as cfg
import db
from registry import tool, AUTO, LOGGED, CONFIRM
from util import fmt_local, parse_when

SCOPES = ["https://www.googleapis.com/auth/calendar"]
CREDS = cfg.DATA / "google_credentials.json"   # OAuth "Desktop app" client JSON from Google Cloud Console
TOKEN = cfg.DATA / "google_token.json"


def _use_google():
    return TOKEN.exists()


def authorize():
    from google_auth_oauthlib.flow import InstalledAppFlow
    if not CREDS.exists():
        raise SystemExit(f"Put your OAuth client file at {CREDS} first (see README).")
    creds = InstalledAppFlow.from_client_secrets_file(str(CREDS), SCOPES).run_local_server(port=0)
    TOKEN.write_text(creds.to_json())
    print("Google Calendar connected.")


def _svc():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    creds = Credentials.from_authorized_user_file(str(TOKEN), SCOPES)
    if not creds.valid and creds.refresh_token:
        creds.refresh(Request())
        TOKEN.write_text(creds.to_json())
    return build("calendar", "v3", credentials=creds, cache_discovery=False)


def _utc(dt):
    return dt.astimezone(timezone.utc).isoformat()


def _list(start, end):
    lines = []
    if _use_google():
        items = _svc().events().list(calendarId="primary", timeMin=start.isoformat(), timeMax=end.isoformat(),
                                     singleEvents=True, orderBy="startTime", maxResults=50).execute().get("items", [])
        for e in items:
            s = e["start"].get("dateTime") or e["start"].get("date")
            lines.append(f"[{e['id']}] {s[:16].replace('T', ' ')} {e.get('summary', '(no title)')}")
    else:
        for r in db.rows("SELECT * FROM events WHERE start>=? AND start<=? ORDER BY start", (_utc(start), _utc(end))):
            s = datetime.fromisoformat(r["start"]).astimezone().strftime("%Y-%m-%d %H:%M")
            lines.append(f"[{r['id']}] {s} {r['title']}")
    return "\n".join(lines) or "No events in that range."


@tool("calendar", AUTO, desc="List calendar events around today.",
      params={"days_ahead": "Days forward from now", "days_back": "Days back from now"})
async def list_events(days_ahead: int = 7, days_back: int = 0):
    now = datetime.now().astimezone()
    return await asyncio.to_thread(_list, now - timedelta(days=days_back), now + timedelta(days=days_ahead))


def _add(title, start, end, notes):
    if _use_google():
        body = {"summary": title, "description": notes,
                "start": {"dateTime": start.isoformat()}, "end": {"dateTime": end.isoformat()}}
        e = _svc().events().insert(calendarId="primary", body=body).execute()
        return f"Added to Google Calendar (id {e['id']})."
    rid = db.execute("INSERT INTO events(title,start,end,notes) VALUES (?,?,?,?)", (title, _utc(start), _utc(end), notes))
    return f"Added to local calendar (id {rid})."


@tool("calendar", LOGGED, desc="Add an event to the user's own calendar (no invitations are sent to anyone else).",
      params={"title": "Event title", "start": "ISO 8601 local start", "end": "ISO 8601 end (default: 1 hour after start)",
              "notes": "Optional notes"})
async def add_event(title: str, start: str, end: str = "", notes: str = ""):
    s = parse_when(start)
    e = parse_when(end) if end else s + timedelta(hours=1)
    msg = await asyncio.to_thread(_add, title, s, e, notes)
    return f"{msg} {title}, {fmt_local(s)}."


def _del(event_id):
    if _use_google():
        _svc().events().delete(calendarId="primary", eventId=event_id).execute()
    else:
        db.execute("DELETE FROM events WHERE id=?", (int(event_id),))


@tool("calendar", CONFIRM, desc="Delete a calendar event by id.", params={"event_id": "Id from list_events"},
      describe=lambda a: f"Delete calendar event {a.get('event_id')}")
async def delete_event(event_id: str):
    await asyncio.to_thread(_del, event_id)
    return "Deleted."
