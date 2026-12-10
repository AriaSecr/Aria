"""Proactive nudges - useful, rare, and under your control.

What it can do: warn about deadlines, ask about tasks you keep postponing, check on work in progress, nudge
routines, send the daily briefing, and check in when a focus session ends.
Your controls (settings): proactive.enabled (off by default), quiet hours, max per day, minimum gap,
allowed categories, and where messages go. Briefings and focus check-ins are things you asked for, so they
ignore the nudge limits, but each happens once. Your own reminders live in scheduler.py and always fire
(unless you set reminders.hold_in_quiet)."""
from dataclasses import dataclass
from datetime import datetime, timedelta

import briefing
import db
import dtparse
import settings

URGENT = {"briefing", "focus"}                           # you asked for these explicitly
NORMAL = {"deadline", "postponed", "followup", "routine"}  # these obey every limit
CATEGORY = {"deadline": "deadlines", "postponed": "followups", "followup": "followups", "routine": "routines"}


@dataclass
class Nudge:
    kind: str
    text: str
    ref: str = ""


def _hm(s):
    h, m = s.split(":")
    return int(h), int(m)


def in_quiet_hours(now):
    now = now.astimezone()
    cur = now.hour * 60 + now.minute
    s, e = (lambda a, b: (a[0] * 60 + a[1], b[0] * 60 + b[1]))(_hm(settings.get("quiet.start")), _hm(settings.get("quiet.end")))
    if s == e:
        return False
    return s <= cur < e if s < e else (cur >= s or cur < e)


def focus_active(now):
    return any(briefing.parse_iso(r["ends_at"]) > now for r in db.rows(
        "SELECT ends_at FROM focus_sessions WHERE ended_at IS NULL"))


def _last_logged(kind, ref):
    r = db.rows("SELECT ts FROM proactive_log WHERE kind=? AND ref=? ORDER BY id DESC LIMIT 1", (kind, str(ref)))
    return briefing.parse_iso(r[0]["ts"]) if r else None


def _recent(kind, ref, now, hours):
    t = _last_logged(kind, ref)
    return bool(t and now - t < timedelta(hours=hours))


def _open_tasks():
    return db.rows("SELECT * FROM tasks WHERE status IN ('todo','doing')")


def _deadlines(now):
    out = []
    for t in _open_tasks():
        d, has_time = briefing.task_due(t)
        if not d or now - d > timedelta(hours=48) or d - now > timedelta(hours=24):
            continue
        if _recent("deadline", t["id"], now, 12):
            continue
        when = dtparse.format_dt(d, not has_time)
        out.append(Nudge("deadline", f"'{t['title']}' was due {when}. Still on it, or shall we move it?" if d < now
                         else f"Heads up: '{t['title']}' is due {when}.", t["id"]))
    return out


def _postponed(now):
    return [Nudge("postponed", f"You've pushed '{t['title']}' back {t['postponed_count']} times. Do you still want "
                               "to do it? I can reschedule it or drop it.", t["id"])
            for t in _open_tasks() if t["postponed_count"] >= 2 and not _recent("postponed", t["id"], now, 72)]


def _followups(now):
    out = []
    for t in db.rows("SELECT * FROM tasks WHERE status='doing'"):
        upd = briefing.parse_iso(t["updated"]) if t["updated"] else None
        if upd and now - upd > timedelta(days=2) and not _recent("followup", t["id"], now, 72):
            out.append(Nudge("followup", f"How's '{t['title']}' going? It's been a couple of days.", t["id"]))
    return out


def _routines(now):
    out, today = [], now.date()
    for r in db.rows("SELECT * FROM routines WHERE enabled=1"):
        if not r["time"] or not briefing.routine_runs_on(r["days"], today.weekday()):
            continue
        h, m = _hm(r["time"])
        start = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if start <= now < start + timedelta(minutes=30) and r["last_nudged"] != str(today):
            out.append(Nudge("routine", f"Routine time: {r['name']}." + (f" {r['description']}" if r["description"] else ""), r["id"]))
    return out


def _briefing(now):
    if not settings.get("briefing.enabled"):
        return []
    h, m = _hm(settings.get("briefing.time"))
    start = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if not (start <= now <= start + timedelta(hours=4)) or _last_logged("briefing", str(now.date())):
        return []
    return [Nudge("briefing", briefing.render(briefing.build(now), now), str(now.date()))]


def _focus_done(now):
    out = []
    for s in db.rows("SELECT * FROM focus_sessions WHERE ended_at IS NULL AND notified=0"):
        if briefing.parse_iso(s["ends_at"]) <= now:
            out.append(Nudge("focus", f"Focus session finished ({s['label']}). How did it go? Tell me if you got it done "
                                      "and I'll update things. A short break is probably a good idea.", s["id"]))
    return out


def collect(now):
    return (_focus_done(now) + _briefing(now) + _deadlines(now) + _postponed(now)
            + _followups(now) + _routines(now))


def _caps_ok(now):
    today_rows = [briefing.parse_iso(r["ts"]) for r in db.rows(
        "SELECT ts FROM proactive_log WHERE kind IN ('deadline','postponed','followup','routine') ORDER BY id DESC LIMIT 200")]
    today_rows = [t for t in today_rows if t.astimezone().date() == now.astimezone().date()]
    if len(today_rows) >= settings.get("proactive.max_per_day"):
        return False
    return not today_rows or now - max(today_rows) >= timedelta(minutes=settings.get("proactive.min_gap_minutes"))


def select(cands, now):
    chosen = [c for c in cands if c.kind in URGENT]
    if settings.get("proactive.enabled") and not in_quiet_hours(now) and not focus_active(now):
        cats = {x.strip() for x in settings.get("proactive.categories").split(",")}
        normal = [c for c in cands if c.kind in NORMAL and CATEGORY[c.kind] in cats]
        if normal and _caps_ok(now):
            chosen.append(normal[0])          # at most one per tick
    return chosen


def record(n, now):
    db.execute("INSERT INTO proactive_log(ts, kind, ref, text) VALUES (?,?,?,?)",
               (now.isoformat(), n.kind, str(n.ref), n.text))
    if n.kind == "routine":
        db.execute("UPDATE routines SET last_nudged=? WHERE id=?", (str(now.date()), n.ref))
    elif n.kind == "focus":
        db.execute("UPDATE focus_sessions SET notified=1 WHERE id=?", (n.ref,))
