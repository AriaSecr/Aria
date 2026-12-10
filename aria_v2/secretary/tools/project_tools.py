"""Projects: objective, status, next steps, decisions, problems, files, deadline, last worked on."""
import json
from datetime import datetime

import db
from registry import tool, AUTO, LOGGED

STATUSES = ("active", "paused", "done", "archived")


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def find_project(name):
    rows = db.rows("SELECT * FROM projects")
    exact = [r for r in rows if r["name"].lower() == name.strip().lower()]
    if exact:
        return exact[0]
    part = [r for r in rows if name.strip().lower() in r["name"].lower()]
    if len(part) == 1:
        return part[0]
    if not part:
        raise ValueError(f"No project matches '{name}'. Projects: {', '.join(r['name'] for r in rows) or '(none yet)'}")
    raise ValueError(f"'{name}' matches several projects: {', '.join(r['name'] for r in part)}. Which one?")


def _add(row, field, text):
    items = json.loads(row[field] or "[]")
    items.append({"ts": _now()[:10], "text": text})
    return json.dumps(items[-50:])


@tool("projects", LOGGED, desc="Create a project to track over time.",
      params={"name": "Project name", "objective": "What it's for", "deadline": "Optional deadline text", "next_steps": "Optional next steps"})
def create_project(name: str, objective: str = "", deadline: str = "", next_steps: str = ""):
    name = " ".join(name.split())
    if not name:
        return "ERROR: a project needs a name."
    if db.rows("SELECT 1 FROM projects WHERE lower(name)=lower(?)", (name,)):
        return f"A project called '{name}' already exists."
    pid = db.execute("INSERT INTO projects(name, objective, deadline, next_steps, last_worked, created) VALUES (?,?,?,?,?,?)",
                     (name, objective, deadline or None, next_steps, _now(), _now()))
    return f"Created project #{pid}: {name}."


@tool("projects", AUTO, desc="List projects.", params={"status": "Blank for active ones, or active/paused/done/archived/all"})
def list_projects(status: str = ""):
    rows = db.rows("SELECT * FROM projects ORDER BY last_worked DESC")
    if status != "all":
        rows = [r for r in rows if r["status"] == (status or "active")]
    return "\n".join(f"{r['name']} [{r['status']}] \u2014 {r['objective'][:80]} (last worked {(r['last_worked'] or '?')[:10]})"
                     for r in rows) or "No projects found."


@tool("projects", LOGGED,
      desc="Get everything about a project (objective, status, summary, next steps, decisions, problems, open tasks) so work "
           "can continue without the user re-explaining. Blank name = the most recent active project if there's only one.",
      params={"name": "Project name (blank if unspecified)"})
def project_context(name: str = ""):
    try:
        if name:
            p = find_project(name)
        else:
            active = db.rows("SELECT * FROM projects WHERE status='active' ORDER BY last_worked DESC")
            if not active:
                return "No active projects yet."
            if len(active) > 1:
                return "Several active projects - ask which one: " + ", ".join(r["name"] for r in active)
            p = active[0]
    except ValueError as e:
        return str(e)
    db.execute("UPDATE projects SET last_worked=? WHERE id=?", (_now(), p["id"]))
    tasks = db.rows("SELECT id, title, due, status FROM tasks WHERE project_id=? AND status IN ('todo','doing')", (p["id"],))
    j = lambda f: "; ".join(f"{i['text']} ({i['ts']})" for i in json.loads(p[f] or "[]")[-6:]) or "none"
    return "\n".join([
        f"PROJECT: {p['name']} [{p['status']}]", f"Objective: {p['objective'] or '(not set)'}",
        f"Summary: {p['summary'] or '(none yet)'}", f"Next steps: {p['next_steps'] or '(none)'}",
        f"Deadline: {p['deadline'] or 'none'}", f"Last worked: {(p['last_worked'] or '?')[:10]}",
        f"Recent decisions: {j('decisions')}", f"Known problems: {j('problems')}",
        f"Important files: {', '.join(i['text'] for i in json.loads(p['files'] or '[]')) or 'none'}",
        "Open tasks: " + ("; ".join(f"#{t['id']} {t['title']}" for t in tasks) or "none")])


@tool("projects", LOGGED,
      desc="Update a project. Use it to keep the summary evolving as work progresses: status, summary, next steps, "
           "or log a decision, a problem, or an important file.",
      params={"name": "Project name", "status": "active, paused, done or archived", "summary": "New overall summary",
              "next_steps": "New next steps", "objective": "New objective", "deadline": "Deadline text",
              "add_decision": "A decision to log", "add_problem": "A problem to log", "add_file": "An important file path/name"})
def update_project(name: str, status: str = "", summary: str = "", next_steps: str = "", objective: str = "",
                   deadline: str = "", add_decision: str = "", add_problem: str = "", add_file: str = ""):
    try:
        p = find_project(name)
    except ValueError as e:
        return f"ERROR: {e}"
    if status and status not in STATUSES:
        return f"ERROR: status must be one of {', '.join(STATUSES)}."
    db.execute("UPDATE projects SET status=?, summary=?, next_steps=?, objective=?, deadline=?, decisions=?, problems=?, "
               "files=?, last_worked=? WHERE id=?",
               (status or p["status"], summary or p["summary"], next_steps or p["next_steps"], objective or p["objective"],
                deadline or p["deadline"], _add(p, "decisions", add_decision) if add_decision else p["decisions"],
                _add(p, "problems", add_problem) if add_problem else p["problems"],
                _add(p, "files", add_file) if add_file else p["files"], _now(), p["id"]))
    return f"Updated project '{p['name']}'."
