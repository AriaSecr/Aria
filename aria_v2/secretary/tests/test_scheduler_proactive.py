from . import _env  # noqa: F401
import asyncio
import unittest
from datetime import datetime, timedelta

import briefing
import db
import proactive
import scheduler
import settings
from .helpers import clean_db


def at(y, mo, d, h=0, mi=0):
    return datetime(y, mo, d, h, mi).astimezone()


class Collector:
    def __init__(self):
        self.msgs = []

    async def __call__(self, text, kind="info"):
        self.msgs.append((kind, text))


def tick(now):
    c = Collector()
    asyncio.run(scheduler.tick(now, c))
    return c.msgs


def add_reminder(text, due, repeat="", done=0):
    return db.execute("INSERT INTO reminders(text, due, repeat, done, category) VALUES (?,?,?,?, 'reminder')",
                      (text, due.isoformat(), repeat, done))


def add_task(title, due=None, has_time=1, status="todo", postponed=0, updated=None, prio="normal"):
    stamp = (updated or datetime.now().astimezone()).isoformat()
    return db.execute("INSERT INTO tasks(title, status, priority, due, due_has_time, created, updated, postponed_count) "
                      "VALUES (?,?,?,?,?,?,?,?)",
                      (title, status, prio, due.isoformat() if due and has_time else (due.date().isoformat() if due else None),
                       has_time, stamp, stamp, postponed))


class TestReminders(unittest.TestCase):
    def setUp(self):
        clean_db()

    def test_fires_once_then_done(self):
        now = at(2026, 11, 20, 9, 0)
        rid = add_reminder("call mum", now - timedelta(minutes=1))
        self.assertEqual(len(tick(now)), 1 + 0)           # reminders only (proactive is off)
        self.assertEqual(tick(now + timedelta(minutes=1)), [])
        self.assertEqual(db.rows("SELECT done FROM reminders WHERE id=?", (rid,))[0]["done"], 1)

    def test_future_reminder_waits(self):
        now = at(2026, 11, 20, 9, 0)
        add_reminder("later", now + timedelta(hours=2))
        self.assertEqual(tick(now), [])

    def test_late_reminder_is_marked_late(self):
        now = at(2026, 11, 20, 14, 0)                      # laptop was asleep since the morning
        add_reminder("take medicine", now - timedelta(hours=5))
        msgs = tick(now)
        self.assertEqual(len(msgs), 1)
        self.assertIn("was due", msgs[0][1])
        self.assertIn("take medicine", msgs[0][1])

    def test_recurring_moves_to_next_occurrence(self):
        fri = at(2026, 11, 20, 9, 0)
        rid = add_reminder("standup", fri, repeat="weekdays")
        tick(fri + timedelta(seconds=30))
        nxt = briefing.parse_iso(db.rows("SELECT due FROM reminders WHERE id=?", (rid,))[0]["due"])
        self.assertEqual((nxt.astimezone().strftime("%a %H:%M")), "Mon 09:00")   # skips the weekend
        self.assertEqual(db.rows("SELECT done FROM reminders WHERE id=?", (rid,))[0]["done"], 0)

    def test_next_due_rules(self):
        now = at(2026, 1, 31, 12, 0)
        f = lambda due, rep: scheduler.next_due(due, rep, now).astimezone().strftime("%Y-%m-%d %H:%M")
        self.assertEqual(f(at(2026, 1, 31, 9, 0), "monthly"), "2026-02-28 09:00")   # clamps to month end
        self.assertEqual(f(at(2026, 1, 1, 9, 0), "daily"), "2026-02-01 09:00")
        self.assertEqual(f(at(2026, 1, 20, 9, 0), "weekly"), "2026-02-03 09:00")
        with self.assertRaises(ValueError):
            f(at(2026, 1, 1, 9, 0), "fortnightly")

    def test_hold_in_quiet_hours(self):
        settings.set_value("reminders.hold_in_quiet", "on")
        add_reminder("late night thing", at(2026, 11, 20, 22, 45))
        self.assertEqual(tick(at(2026, 11, 20, 23, 0)), [])        # quiet 22:30-08:00: held
        self.assertEqual(len(tick(at(2026, 11, 21, 8, 5))), 1)      # delivered when quiet hours end
        clean_db()
        add_reminder("normal setting", at(2026, 11, 20, 22, 45))
        self.assertEqual(len(tick(at(2026, 11, 20, 23, 0))), 1)     # default: your own reminders always fire


class TestProactive(unittest.TestCase):
    def setUp(self):
        clean_db()
        self.now = at(2026, 11, 20, 14, 0)

    def kinds(self, now=None):
        return [k for k, _ in tick(now or self.now)]

    def test_off_by_default_no_nudges(self):
        add_task("coursework", self.now + timedelta(hours=3))
        self.assertEqual(self.kinds(), [])

    def test_deadline_nudge_once_not_repeated(self):
        settings.set_value("proactive.enabled", "on")
        add_task("coursework", self.now + timedelta(hours=3))
        self.assertEqual(self.kinds(), ["deadline"])
        self.assertEqual(self.kinds(self.now + timedelta(minutes=5)), [])          # not again within 12h
        add_task("far away", self.now + timedelta(days=5))
        self.assertEqual(self.kinds(self.now + timedelta(hours=2)), [])            # not due soon

    def test_limits_gap_and_daily_cap(self):
        settings.set_value("proactive.enabled", "on")
        settings.set_value("proactive.min_gap_minutes", "60")
        add_task("one", self.now + timedelta(hours=2))
        add_task("two", self.now + timedelta(hours=3))
        self.assertEqual(self.kinds(), ["deadline"])                                # max one per tick
        self.assertEqual(self.kinds(self.now + timedelta(minutes=20)), [])          # min gap
        self.assertEqual(self.kinds(self.now + timedelta(minutes=70)), ["deadline"])
        settings.set_value("proactive.max_per_day", "2")
        add_task("three", self.now + timedelta(hours=6))
        self.assertEqual(self.kinds(self.now + timedelta(hours=3)), [])             # daily cap reached

    def test_quiet_hours_focus_and_categories_block(self):
        settings.set_value("proactive.enabled", "on")
        add_task("late", at(2026, 11, 21, 7, 0))
        self.assertEqual(self.kinds(at(2026, 11, 20, 23, 30)), [])                  # quiet hours (22:30-08:00)
        clean_db()
        settings.set_value("proactive.enabled", "on")
        add_task("coursework", self.now + timedelta(hours=3))
        db.execute("INSERT INTO focus_sessions(label, started, ends_at) VALUES ('deep work', ?, ?)",
                   (self.now.isoformat(), (self.now + timedelta(hours=1)).isoformat()))
        self.assertEqual(self.kinds(), [])                                         # focus session running: stay quiet
        self.assertEqual(self.kinds(self.now + timedelta(hours=1, minutes=5)).count("focus"), 1)  # then check in
        clean_db()
        settings.set_value("proactive.enabled", "on")
        settings.set_value("proactive.categories", "routines")
        add_task("coursework", self.now + timedelta(hours=3))
        self.assertEqual(self.kinds(), [])                                         # deadlines category disabled

    def test_postponed_followup_wording(self):
        settings.set_value("proactive.enabled", "on")
        add_task("backend task", None, postponed=3)
        msgs = tick(self.now)
        self.assertEqual(msgs[0][0], "postponed")
        self.assertIn("Do you still want to do it", msgs[0][1])
        self.assertEqual(tick(self.now + timedelta(days=1)), [])                   # not nagging daily

    def test_in_progress_followup(self):
        settings.set_value("proactive.enabled", "on")
        add_task("report", None, status="doing", updated=self.now - timedelta(days=3))
        self.assertEqual(self.kinds(), ["followup"])

    def test_routine_window_once_per_day(self):
        settings.set_value("proactive.enabled", "on")
        db.execute("INSERT INTO routines(name, days, time, description) VALUES ('Study block','weekdays','14:00','Phone away.')")
        self.assertEqual(self.kinds(self.now + timedelta(minutes=5)), ["routine"])
        self.assertEqual(self.kinds(self.now + timedelta(minutes=10)), [])
        clean_db()
        settings.set_value("proactive.enabled", "on")
        db.execute("INSERT INTO routines(name, days, time) VALUES ('Weekday only','weekdays','14:00')")
        self.assertEqual(self.kinds(at(2026, 11, 21, 14, 5)), [])                   # Saturday: no nudge
        self.assertEqual(self.kinds(self.now + timedelta(hours=1)), [])             # window (30 min) passed

    def test_briefing_once_on_time(self):
        settings.set_value("briefing.enabled", "on")
        settings.set_value("briefing.time", "08:30")
        add_task("coursework", at(2026, 11, 20, 17, 0))
        self.assertEqual(self.kinds(at(2026, 11, 20, 8, 0)), [])                    # too early
        msgs = tick(at(2026, 11, 20, 8, 35))
        self.assertEqual(msgs[0][0], "briefing")
        self.assertIn("coursework", msgs[0][1])
        self.assertEqual(tick(at(2026, 11, 20, 9, 0)), [])                          # only once a day
        clean_db()
        settings.set_value("briefing.enabled", "on")
        self.assertEqual(self.kinds(at(2026, 11, 20, 14, 0)), [])                   # >4h late: skipped, not blurted out

    def test_focus_checkin_works_even_when_proactive_off(self):
        db.execute("INSERT INTO focus_sessions(label, started, ends_at) VALUES ('essay', ?, ?)",
                   ((self.now - timedelta(minutes=30)).isoformat(), (self.now - timedelta(minutes=1)).isoformat()))
        msgs = tick(self.now)
        self.assertEqual(msgs[0][0], "focus")
        self.assertIn("essay", msgs[0][1])
        self.assertEqual(tick(self.now + timedelta(minutes=1)), [])


class TestBriefingRender(unittest.TestCase):
    def setUp(self):
        clean_db()

    def test_content_and_weather(self):
        now = at(2026, 11, 20, 8, 30)
        add_task("overdue thing", at(2026, 11, 18, 17, 0))
        add_task("today thing", at(2026, 11, 20, 17, 0))
        add_task("pushed", None, postponed=2)
        add_reminder("ring dentist", at(2026, 11, 20, 12, 0))
        db.execute("INSERT INTO routines(name, days, time) VALUES ('Gym','daily','18:00')")
        settings.set_value("briefing.weather", "on")
        settings.set_value("briefing.lat", "51.5")
        settings.set_value("briefing.lon", "-0.12")
        fake = lambda url: {"current": {"temperature_2m": 9.4, "weather_code": 61},
                            "daily": {"temperature_2m_max": [11.2], "temperature_2m_min": [6.1], "precipitation_probability_max": [70]}}
        text = briefing.render(briefing.build(now, weather_fetch=fake), now)
        for needle in ("overdue thing", "today thing", "ring dentist", "Gym", "light rain", "70%", "keep pushing back"):
            self.assertIn(needle, text)
        self.assertLess(len(text.splitlines()), 12)

    def test_empty_and_weather_failure(self):
        now = at(2026, 11, 20, 8, 30)
        settings.set_value("briefing.weather", "on")
        settings.set_value("briefing.lat", "1")
        settings.set_value("briefing.lon", "1")

        def boom(url):
            raise OSError("offline")
        text = briefing.render(briefing.build(now, weather_fetch=boom), now)
        self.assertIn("clear day", text)
        self.assertNotIn("Weather", text)


if __name__ == "__main__":
    unittest.main()
