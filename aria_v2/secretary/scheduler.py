"""Background clock: fires your reminders and lets the proactive system speak. It polls every ~20 seconds
instead of using timers, so reminders still fire after your laptop sleeps (late ones are marked as such)."""
import asyncio
import calendar as _cal
from datetime import datetime, timedelta

import briefing
import db
import notify
import proactive
import settings

REPEATS = ("daily", "weekdays", "weekly", "monthly")


def _add_months(d, n):
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    return d.replace(year=y, month=m, day=min(d.day, _cal.monthrange(y, m)[1]))


def next_due(due, repeat, now):
    """Next occurrence strictly after `now`, keeping the same wall-clock time (also across BST/GMT)."""
    cur = due.astimezone().replace(tzinfo=None)
    limit = now.astimezone().replace(tzinfo=None)
    k = 0
    while cur <= limit or (repeat == "weekdays" and cur.weekday() >= 5):
        if repeat == "daily" or repeat == "weekdays":
            cur += timedelta(days=1)
        elif repeat == "weekly":
            cur += timedelta(days=7)
        elif repeat == "monthly":
            k += 1
            cur = _add_months(due.astimezone().replace(tzinfo=None), k)
        else:
            raise ValueError(f"unknown repeat '{repeat}'")
    return cur.astimezone()


async def tick(now=None, deliver=None):
    """One pass. Returns the ids of reminders that fired."""
    now = (now or datetime.now()).astimezone()
    deliver = deliver or notify.broadcast
    fired = []
    if not (settings.get("reminders.hold_in_quiet") and proactive.in_quiet_hours(now)):
        for r in db.rows("SELECT * FROM reminders WHERE done=0"):
            due = briefing.parse_iso(r["due"])
            if due > now:
                continue
            late = now - due > timedelta(minutes=5)
            prefix = f"⏰ (was due {due:%a %H:%M}) " if late else "⏰ "
            await deliver(prefix + r["text"], "reminder")
            fired.append(r["id"])
            if r["repeat"] in REPEATS:
                db.execute("UPDATE reminders SET due=?, fired_at=? WHERE id=?",
                           (next_due(due, r["repeat"], now).isoformat(), now.isoformat(), r["id"]))
            else:
                db.execute("UPDATE reminders SET done=1, fired_at=? WHERE id=?", (now.isoformat(), r["id"]))
    for n in proactive.select(proactive.collect(now), now):
        await deliver(n.text, n.kind)
        proactive.record(n, now)
    return fired


async def run(stop, interval=20):
    while not stop.is_set():
        try:
            await tick()
        except Exception as e:   # never let one bad row kill the clock
            print("[scheduler] error:", e)
        try:
            await asyncio.wait_for(stop.wait(), interval)
        except asyncio.TimeoutError:
            pass
