"""Routines: gentle recurring prompts (morning, study, gym, sleep...). Nudges obey your proactive settings."""
import db
import dtparse
from registry import tool, AUTO, LOGGED, CONFIRM

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _days(text):
    d = (text or "daily").lower().replace(" ", "")
    if d in ("daily", "weekdays", "weekends"):
        return d
    parts = d.split(",")
    return d if parts and all(p in DAYS for p in parts) else None


@tool("routines", LOGGED, desc="Add a routine that Aria gently nudges at a set time.",
      params={"name": "e.g. 'Study block'", "time": "e.g. 07:30 or 7:30am", "days": "daily, weekdays, weekends, or e.g. mon,wed,fri",
              "description": "Optional detail"})
def add_routine(name: str, time: str, days: str = "daily", description: str = ""):
    tm, q = dtparse.parse_clock(time)
    if q:
        return f"NEEDS CLARIFICATION - ask the user, don't guess: {q}"
    d = _days(days)
    if not d:
        return "ERROR: days must be daily, weekdays, weekends, or a list like mon,wed,fri."
    rid = db.execute("INSERT INTO routines(name, description, days, time) VALUES (?,?,?,?)",
                     (name.strip(), description, d, f"{tm[0]:02d}:{tm[1]:02d}"))
    return f"Routine #{rid} added: {name} at {tm[0]:02d}:{tm[1]:02d} ({d})."


@tool("routines", AUTO, desc="List routines.")
def list_routines():
    rows = db.rows("SELECT * FROM routines ORDER BY time")
    return "\n".join(f"#{r['id']} {r['name']} \u2014 {r['time']} ({r['days']}){'' if r['enabled'] else ' [paused]'}"
                     + (f" \u2014 {r['description']}" if r["description"] else "") for r in rows) or "No routines yet."


@tool("routines", LOGGED, desc="Change a routine's name, time, days or description.",
      params={"routine_id": "Id from list_routines", "name": "New name", "time": "New time", "days": "New days", "description": "New description"})
def update_routine(routine_id: int, name: str = "", time: str = "", days: str = "", description: str = ""):
    r = db.rows("SELECT * FROM routines WHERE id=?", (routine_id,))
    if not r:
        return "No routine with that id."
    t = r[0]["time"]
    if time:
        tm, q = dtparse.parse_clock(time)
        if q:
            return f"NEEDS CLARIFICATION - ask the user, don't guess: {q}"
        t = f"{tm[0]:02d}:{tm[1]:02d}"
    d = r[0]["days"]
    if days:
        d = _days(days)
        if not d:
            return "ERROR: days must be daily, weekdays, weekends, or a list like mon,wed,fri."
    db.execute("UPDATE routines SET name=?, time=?, days=?, description=? WHERE id=?",
               (name or r[0]["name"], t, d, description or r[0]["description"], routine_id))
    return "Routine updated."


@tool("routines", LOGGED, desc="Pause or resume a routine.", params={"routine_id": "Id", "enabled": "True to resume, False to pause"})
def set_routine_enabled(routine_id: int, enabled: bool):
    n = db.execute_rowcount("UPDATE routines SET enabled=? WHERE id=?", (1 if enabled else 0, routine_id))
    return ("Resumed." if enabled else "Paused.") if n else "No routine with that id."


@tool("routines", CONFIRM, desc="Delete a routine permanently.", params={"routine_id": "Id"},
      describe=lambda a: f"Delete routine #{a.get('routine_id')}")
def remove_routine(routine_id: int):
    return "Deleted." if db.execute_rowcount("DELETE FROM routines WHERE id=?", (routine_id,)) else "No routine with that id."
