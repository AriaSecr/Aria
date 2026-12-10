from . import _env  # noqa: F401
import unittest
from datetime import datetime

import dtparse

NOW = datetime(2026, 11, 20, 14, 0)   # a Friday, 2pm


def p(text):
    return dtparse.parse(text, NOW)


def fmt(r):
    return r.dt.astimezone().strftime("%Y-%m-%d %H:%M")


class TestDates(unittest.TestCase):
    def test_clear_cases(self):
        self.assertEqual(fmt(p("tomorrow at 5pm")), "2026-11-21 17:00")
        self.assertEqual(fmt(p("noon tomorrow")), "2026-11-21 12:00")
        self.assertEqual(fmt(p("tomorrow at 09:00")), "2026-11-21 09:00")
        self.assertEqual(fmt(p("in 2 hours")), "2026-11-20 16:00")
        self.assertEqual(fmt(p("in half an hour")), "2026-11-20 14:30")
        self.assertEqual(fmt(p("monday at 10am")), "2026-11-23 10:00")
        self.assertEqual(fmt(p("tonight at 8pm")), "2026-11-20 20:00")
        self.assertEqual(fmt(p("at 17")), "2026-11-20 17:00")
        self.assertEqual(fmt(p("5:30pm")), "2026-11-20 17:30")
        self.assertEqual(fmt(p("2026-12-01T09:30:00")), "2026-12-01 09:30")

    def test_date_only(self):
        r = p("tomorrow")
        self.assertTrue(r.ok and r.date_only and fmt(r).startswith("2026-11-21"))
        self.assertTrue(p("this friday").date_only)

    def test_ambiguity_asks_instead_of_guessing(self):
        for text in ["friday", "at 5", "tonight", "next monday", "at 1pm", "5:30"]:
            r = p(text)
            self.assertTrue(r.question and not r.ok, f"{text!r} should ask a question, got {r}")
        self.assertIn("next Friday", p("friday").question)

    def test_next_weekday_on_same_weekday_is_clear(self):
        self.assertEqual(fmt(p("next friday")), "2026-11-27 00:00")

    def test_explicit_dates_and_notes(self):
        r = p("15 march")
        self.assertEqual(fmt(r), "2027-03-15 00:00")
        self.assertIn("assumed 2027", r.note)
        r = p("03/04")                       # UK: 3 April; already past this year -> 2027
        self.assertEqual(fmt(r), "2027-04-03 00:00")
        self.assertIn("day/month", r.note)
        self.assertEqual(fmt(p("3rd of april 2027")), "2027-04-03 00:00")

    def test_errors(self):
        self.assertTrue(p("31 feb").error)
        self.assertTrue(p("banana").error)
        self.assertTrue(p("").error)
        self.assertTrue(p("tomorrow morning").error)   # vague: must ask, not guess a time


if __name__ == "__main__":
    unittest.main()
