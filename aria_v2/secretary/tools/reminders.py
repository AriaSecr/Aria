"""Reminders. The clock that fires them lives in scheduler.py; these tools just edit the table."""
from datetime import datetime, timedelta

import db
import dtparse
import scheduler
from registry import tool, AUTO, LOGGED
from tools import _when


def _now():
    return datetime.now().astimezone()


@tool("reminders", LOGGED,
      desc="Create a reminder (laptop notification + phone message at that time). 'when' can be natural language "
           "('tomorrow at 5pm', 'in 2 hours') or ISO 8601. If the time is ambiguous this returns a question to ask the user.",
      params={"text": "What to remind about", "when": "When, e.g. 'friday at 9am' or 2026-11-21T09:00:00",
              "repeat": "none, daily, weekdays, weekly or monthly"})
def create_reminder(text: str, when: str, repeat: str = "none"):
    try:
        r = _when.resolve(when, need_time=True)
    except _when.Clarify as c:
        return _when.needs(c)
    repeat = (repeat or "none").lower()
    if repeat not in ("none", "") + scheduler.REPEATS:
        return f"ERROR: repeat must be none, {', '.join(scheduler.REPEATS)}."
    if r.dt <= _now() and repeat in ("none", ""):
        return "ERROR: that time is in the past."
    rid = db.execute("INSERT INTO reminders(text, due, repeat, category) VALUES (?,?,?, 'reminder')",
                     (text, r.dt.isoformat(), "" if repeat == "none" else repeat))
    msg = f"Reminder #{rid} set for {dtparse.format_dt(r.dt)}" + (f", repeating {repeat}" if repeat != "none" else "") + "."
    return msg + (f" ({r.note})" if r.note else "")


@tool("reminders", AUTO, desc="List pending reminders.")
def list_reminders():
    rows = db.rows("SELECT * FROM reminders WHERE done=0 ORDER BY due")
    return "\n".join(f"#{x['id']} {dtparse.format_dt(datetime.fromisoformat(x['due']))} \u2014 {x['text']}"
                     + (f" (repeats {x['repeat']})" if x["repeat"] else "") for x in rows) or "No pending reminders."


@tool("reminders", LOGGED, desc="Cancel a reminder by id.", params={"reminder_id": "Id from list_reminders"})
def cancel_reminder(reminder_id: int):
    n = db.execute_rowcount("UPDATE reminders SET done=1 WHERE id=?", (reminder_id,))
    return "Cancelled." if n else "No reminder with that id."


@tool("reminders", LOGGED, desc="Snooze a reminder (works on one that just went off too).",
      params={"reminder_id": "Id of the reminder", "minutes": "Minutes from now (default 10)"})
def snooze_reminder(reminder_id: int, minutes: int = 10):
    if not 1 <= minutes <= 60 * 24 * 7:
        return "ERROR: minutes must be between 1 and 10080."
    due = _now() + timedelta(minutes=minutes)
    n = db.execute_rowcount("UPDATE reminders SET due=?, done=0, snoozed_count=snoozed_count+1 WHERE id=?",
                            (due.isoformat(), reminder_id))
    return f"Snoozed until {dtparse.format_dt(due)}." if n else "No reminder with that id."
