"""Focus sessions: you start and end them; Aria checks in when time is up. Supportive, never controlling."""
from datetime import datetime, timedelta

import briefing
import db
import settings
from registry import tool, AUTO, LOGGED


def _now():
    return datetime.now().astimezone()


def _active():
    r = db.rows("SELECT * FROM focus_sessions WHERE ended_at IS NULL ORDER BY id DESC LIMIT 1")
    return r[0] if r else None


@tool("focus", LOGGED, desc="Start a focus session on a task (id) or a free-text label. Aria checks in when it ends.",
      params={"task": "Task id or a short label for what to focus on", "minutes": "Length (0 = the user's default)"})
def start_focus(task: str = "", minutes: int = 0):
    cur = _active()
    if cur:
        left = max(0, int((briefing.parse_iso(cur["ends_at"]) - _now()).total_seconds() // 60))
        return f"A focus session is already running ({cur['label']}, ~{left} min left). End it first if you want a new one."
    minutes = minutes or settings.get("focus.default_minutes")
    if not 1 <= minutes <= 240:
        return "ERROR: minutes must be between 1 and 240."
    task_id, label = None, task.strip() or "focus time"
    if task.strip().isdigit():
        t = db.rows("SELECT id, title FROM tasks WHERE id=?", (int(task),))
        if not t:
            return "No task with that id."
        task_id, label = t[0]["id"], t[0]["title"]
        db.execute("UPDATE tasks SET status='doing', updated=? WHERE id=? AND status='todo'", (_now().isoformat(), task_id))
    end = _now() + timedelta(minutes=minutes)
    db.execute("INSERT INTO focus_sessions(task_id, label, started, ends_at) VALUES (?,?,?,?)",
               (task_id, label, _now().isoformat(), end.isoformat()))
    return f"Focus session started: {label}, {minutes} min (until {end:%H:%M}). Other nudges are paused until then."


@tool("focus", LOGGED, desc="End the current focus session and record whether the task got done.",
      params={"completed": "True if the user finished what they intended"})
def end_focus(completed: bool = False):
    cur = _active()
    if not cur:
        return "No focus session is running."
    db.execute("UPDATE focus_sessions SET ended_at=?, completed=?, notified=1 WHERE id=?",
               (_now().isoformat(), 1 if completed else 0, cur["id"]))
    if completed and cur["task_id"]:
        db.execute("UPDATE tasks SET status='done', completed=?, updated=? WHERE id=?",
                   (_now().isoformat(), _now().isoformat(), cur["task_id"]))
    return ("Nice, session complete" + (" and the task is ticked off" if cur["task_id"] else "") + ". Take a short break."
            if completed else "Session ended. No pressure - want to try another round or change the plan?")


@tool("focus", AUTO, desc="Is a focus session running, and how long is left?")
def focus_status():
    cur = _active()
    if not cur:
        return "No focus session running."
    left = int((briefing.parse_iso(cur["ends_at"]) - _now()).total_seconds() // 60)
    return f"Focusing on '{cur['label']}': {left} min left." if left > 0 else f"'{cur['label']}' time is up - waiting to hear how it went."
