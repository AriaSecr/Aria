"""Tasks: add, list, complete, move, cancel, and spot what you keep putting off."""
from datetime import datetime, timedelta

import briefing
import db
import dtparse
from registry import tool, AUTO, LOGGED
from tools import _when
from tools.project_tools import find_project

PRIORITIES = ("low", "normal", "high")
STATUSES = ("todo", "doing", "done", "cancelled")


def _now():
    return datetime.now().astimezone()


def _fmt(t):
    d, has_time = briefing.task_due(t)
    parts = [f"#{t['id']} [{t['priority']}] {t['title']}"]
    if d:
        over = d < _now()
        parts.append(f"due {dtparse.format_dt(d, not has_time)}" + (" (OVERDUE)" if over and t["status"] in ("todo", "doing") else ""))
    if t["status"] != "todo":
        parts.append(t["status"])
    if t["postponed_count"]:
        parts.append(f"pushed back {t['postponed_count']}x")
    if t["project_id"]:
        p = db.rows("SELECT name FROM projects WHERE id=?", (t["project_id"],))
        if p:
            parts.append(f"project: {p[0]['name']}")
    return " \u2014 ".join(parts[:1]) + ("  \u00b7  " + " \u00b7 ".join(parts[1:]) if len(parts) > 1 else "")


def _store_due(r):
    return (r.dt.astimezone().date().isoformat(), 0) if r.date_only else (r.dt.isoformat(), 1)


def _get(task_id):
    r = db.rows("SELECT * FROM tasks WHERE id=?", (task_id,))
    return r[0] if r else None


@tool("tasks", LOGGED,
      desc="Add a task. 'due' can be natural language ('friday', 'tomorrow at 5pm'); if ambiguous this returns a "
           "question to ask the user. Optionally add a reminder N minutes before the deadline.",
      params={"title": "Short task title", "due": "Optional deadline", "priority": "low, normal or high",
              "notes": "Optional notes", "project": "Optional project name", "remind_minutes_before": "Optional: reminder this many minutes before due"})
def add_task(title: str, due: str = "", priority: str = "normal", notes: str = "", project: str = "",
             remind_minutes_before: int = 0):
    title = " ".join(title.split())
    if not title:
        return "ERROR: a task needs a title."
    if priority not in PRIORITIES:
        return f"ERROR: priority must be one of {', '.join(PRIORITIES)}."
    pid = None
    if project:
        try:
            pid = find_project(project)["id"]
        except ValueError as e:
            return f"ERROR: {e}"
    due_val, has_time, note = None, 0, ""
    if due:
        try:
            r = _when.resolve(due)
        except _when.Clarify as c:
            return _when.needs(c)
        due_val, has_time = _store_due(r)
        note = r.note
    now = _now().isoformat()
    tid = db.execute("INSERT INTO tasks(title, notes, priority, due, due_has_time, created, updated, project_id) "
                     "VALUES (?,?,?,?,?,?,?,?)", (title, notes, priority, due_val, has_time, now, now, pid))
    msg = f"Added task #{tid}: {title}" + (f" (due {dtparse.format_dt(r.dt, r.date_only)})" if due_val else "") + "."
    if note:
        msg += f" ({note})"
    if remind_minutes_before > 0:
        if not due_val:
            msg += " I didn't add a reminder because the task has no deadline."
        elif not has_time:
            msg += (" NEEDS CLARIFICATION - ask the user, don't guess: the deadline has no time of day, so what time "
                    "should the reminder go off?")
        else:
            rem = r.dt - timedelta(minutes=remind_minutes_before)
            if rem > _now():
                db.execute("INSERT INTO reminders(text, due, category, task_id) VALUES (?,?, 'deadline', ?)",
                           (f"Due soon: {title}", rem.isoformat(), tid))
                msg += f" Reminder set for {dtparse.format_dt(rem)}."
            else:
                msg += " That reminder time has already passed, so I skipped it."
    return msg


@tool("tasks", AUTO, desc="List tasks. view: open, today, overdue, upcoming (next 7 days), postponed, done, all.",
      params={"view": "open, today, overdue, upcoming, postponed, done or all", "project": "Optional project name"})
def list_tasks(view: str = "open", project: str = ""):
    rows = db.rows("SELECT * FROM tasks ORDER BY id")
    if project:
        try:
            pid = find_project(project)["id"]
        except ValueError as e:
            return f"ERROR: {e}"
        rows = [t for t in rows if t["project_id"] == pid]
    now, today = _now(), _now().date()
    openr = [t for t in rows if t["status"] in ("todo", "doing")]

    def due_date(t):
        d, _ = briefing.task_due(t)
        return d
    views = {
        "open": openr,
        "today": [t for t in openr if due_date(t) and due_date(t).date() == today],
        "overdue": [t for t in openr if due_date(t) and due_date(t) < now],
        "upcoming": [t for t in openr if due_date(t) and today < due_date(t).date() <= today + timedelta(days=7)],
        "postponed": [t for t in openr if t["postponed_count"] >= 1],
        "done": [t for t in rows if t["status"] == "done"][-15:],
        "all": rows,
    }
    if view not in views:
        return f"ERROR: view must be one of {', '.join(views)}."
    order = {"high": 0, "normal": 1, "low": 2}
    sel = sorted(views[view], key=lambda t: (order.get(t["priority"], 1), t["due"] or "9"))
    return "\n".join(_fmt(t) for t in sel) or f"No tasks in '{view}'."


@tool("tasks", LOGGED, desc="Mark a task as done.", params={"task_id": "Task id"})
def complete_task(task_id: int):
    t = _get(task_id)
    if not t:
        return "No task with that id."
    now = _now().isoformat()
    db.execute("UPDATE tasks SET status='done', completed=?, updated=? WHERE id=?", (now, now, task_id))
    db.execute("UPDATE reminders SET done=1 WHERE task_id=? AND done=0", (task_id,))
    return f"Done: {t['title']}."


@tool("tasks", LOGGED,
      desc="Change a task: title, due (natural language; 'none' clears it), priority, status (todo/doing/done/cancelled) or notes. "
           "Moving the deadline later counts as postponing it.",
      params={"task_id": "Task id", "title": "New title", "due": "New deadline or 'none'", "priority": "low, normal or high",
              "status": "todo, doing, done or cancelled", "notes": "New notes"})
def update_task(task_id: int, title: str = "", due: str = "", priority: str = "", status: str = "", notes: str = ""):
    t = _get(task_id)
    if not t:
        return "No task with that id."
    if priority and priority not in PRIORITIES:
        return f"ERROR: priority must be one of {', '.join(PRIORITIES)}."
    if status and status not in STATUSES:
        return f"ERROR: status must be one of {', '.join(STATUSES)}."
    new_due, new_time, postponed, note, r = t["due"], t["due_has_time"], t["postponed_count"], "", None
    if due:
        if due.lower() in ("none", "clear", "remove"):
            new_due, new_time = None, 0
        else:
            try:                                   # resolve FIRST: if unclear, change nothing
                r = _when.resolve(due)
            except _when.Clarify as c:
                return _when.needs(c)
            new_due, new_time = _store_due(r)
            note = r.note
            old, _ = briefing.task_due(t)
            new, _ = briefing.task_due({"due": new_due, "due_has_time": new_time})
            if old and new > old:
                postponed += 1
    now = _now().isoformat()
    db.execute("UPDATE tasks SET title=?, due=?, due_has_time=?, priority=?, status=?, notes=?, postponed_count=?, "
               "updated=?, completed=CASE WHEN ?='done' THEN ? ELSE completed END WHERE id=?",
               (title or t["title"], new_due, new_time, priority or t["priority"], status or t["status"],
                notes or t["notes"], postponed, now, status, now, task_id))
    moved = ""
    if r and t["due"] and t["due_has_time"] and new_time:      # shift linked reminders by the same amount
        delta = briefing.parse_iso(new_due) - briefing.parse_iso(t["due"])
        for rem in db.rows("SELECT * FROM reminders WHERE task_id=? AND done=0", (task_id,)):
            db.execute("UPDATE reminders SET due=? WHERE id=?", ((briefing.parse_iso(rem["due"]) + delta).isoformat(), rem["id"]))
            moved = " Linked reminder(s) moved with it."
    elif r and db.rows("SELECT 1 FROM reminders WHERE task_id=? AND done=0", (task_id,)):
        moved = " Its reminder was NOT moved (no exact time) - ask if they want a new one."
    msg = f"Updated task #{task_id}." + (f" Now due {dtparse.format_dt(r.dt, r.date_only)}." if r else "")
    return msg + (f" ({note})" if note else "") + moved + (f" It's been pushed back {postponed}x." if postponed > t["postponed_count"] else "")


@tool("tasks", LOGGED, desc="Cancel a task (kept in history, no longer open).", params={"task_id": "Task id"})
def cancel_task(task_id: int):
    t = _get(task_id)
    if not t:
        return "No task with that id."
    db.execute("UPDATE tasks SET status='cancelled', updated=? WHERE id=?", (_now().isoformat(), task_id))
    db.execute("UPDATE reminders SET done=1 WHERE task_id=? AND done=0", (task_id,))
    return f"Cancelled: {t['title']}."


@tool("tasks", AUTO, desc="What the user has been putting off: tasks pushed back 2+ times or overdue by more than a day.")
def what_am_i_putting_off():
    now = _now()
    out = []
    for t in db.rows("SELECT * FROM tasks WHERE status IN ('todo','doing')"):
        d, _ = briefing.task_due(t)
        if t["postponed_count"] >= 2 or (d and now - d > timedelta(days=1)):
            out.append(_fmt(t))
    return "\n".join(out) or "Nothing stands out - no repeatedly postponed or long-overdue tasks."
