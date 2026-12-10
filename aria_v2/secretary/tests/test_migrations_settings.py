from . import _env  # noqa: F401
import os
import sqlite3
import tempfile
import unittest

import migrations

OLD_SCHEMA = """
CREATE TABLE reminders(id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT, due TEXT, repeat TEXT DEFAULT '', done INTEGER DEFAULT 0);
CREATE TABLE events(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, start TEXT, end TEXT, notes TEXT DEFAULT '');
CREATE VIRTUAL TABLE facts USING fts5(text, created UNINDEXED);
"""


def conn_for(path):
    c = sqlite3.connect(path, isolation_level=None)
    c.row_factory = sqlite3.Row
    return c


class TestMigration(unittest.TestCase):
    def test_existing_user_database_is_preserved_and_backed_up(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "old.db")
        c = conn_for(path)
        for stmt in OLD_SCHEMA.strip().split(";"):
            if stmt.strip():
                c.execute(stmt)
        c.execute("INSERT INTO reminders(text,due,repeat,done) VALUES ('call mum','2026-12-01T09:00:00+00:00','weekly',0)")
        c.execute("INSERT INTO reminders(text,due,repeat,done) VALUES ('old one','2026-01-01T09:00:00+00:00','',1)")
        c.execute("INSERT INTO events(title,start,end) VALUES ('dentist','2026-12-02T10:00:00+00:00','2026-12-02T11:00:00+00:00')")
        for f in ("I prefer window seats", "I am allergic to peanuts", "My course is Computer Science"):
            c.execute("INSERT INTO facts(text, created) VALUES (?, '2026-09-01')", (f,))

        backup = migrations.run(c, path, os.path.join(d, "backups"))

        self.assertTrue(backup and os.path.exists(backup), "a backup must be taken before changing user data")
        self.assertEqual(migrations.current_version(c), max(m[0] for m in migrations.MIGRATIONS))
        r = c.execute("SELECT * FROM reminders ORDER BY id").fetchall()
        self.assertEqual([x["text"] for x in r], ["call mum", "old one"])
        self.assertEqual(r[0]["repeat"], "weekly")
        self.assertEqual(r[0]["category"], "reminder")                       # new column, sensible default
        self.assertEqual(c.execute("SELECT COUNT(*) FROM events").fetchone()[0], 1)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM facts").fetchone()[0], 3)       # old table untouched
        mem = c.execute("SELECT text, category, source FROM memories ORDER BY id").fetchall()
        self.assertEqual(len(mem), 3)                                                    # copied over
        self.assertTrue(all(m["source"] == "migrated" for m in mem))
        hit = c.execute("SELECT m.text FROM memories_fts f JOIN memories m ON m.id=f.rowid "
                        "WHERE memories_fts MATCH 'seat'").fetchall()
        self.assertEqual(len(hit), 1)                                       # stemming: 'seat' finds 'seats'
        # the backup is a true pre-upgrade copy
        b = conn_for(backup)
        names = {x[0] for x in b.execute("SELECT name FROM sqlite_master")}
        self.assertNotIn("memories", names)
        self.assertEqual(b.execute("SELECT COUNT(*) FROM reminders").fetchone()[0], 2)
        # running again changes nothing and makes no duplicate memories
        self.assertIsNone(migrations.run(c, path, os.path.join(d, "backups")))
        self.assertEqual(c.execute("SELECT COUNT(*) FROM memories").fetchone()[0], 3)

    def test_fresh_database_needs_no_backup(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "new.db")
        c = conn_for(path)
        self.assertIsNone(migrations.run(c, path, os.path.join(d, "backups")))
        names = {x[0] for x in c.execute("SELECT name FROM sqlite_master")}
        for t in ("tasks", "projects", "routines", "focus_sessions", "settings", "messages", "memories"):
            self.assertIn(t, names)

    def test_failed_migration_rolls_back(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "x.db")
        c = conn_for(path)
        migrations.run(c, path, os.path.join(d, "b"))
        before = migrations.current_version(c)

        @migrations.migration(99, "deliberately broken")
        def broken(conn):
            conn.execute("CREATE TABLE half_done(x)")
            raise RuntimeError("boom")
        try:
            with self.assertRaises(RuntimeError):
                migrations.run(c, path, os.path.join(d, "b"))
        finally:
            migrations.MIGRATIONS[:] = [m for m in migrations.MIGRATIONS if m[0] != 99]
        names = {x[0] for x in c.execute("SELECT name FROM sqlite_master")}
        self.assertNotIn("half_done", names)
        self.assertEqual(migrations.current_version(c), before)


class TestSettings(unittest.TestCase):
    def setUp(self):
        from .helpers import clean_db
        clean_db()

    def test_defaults_set_get_validate(self):
        import settings
        self.assertFalse(settings.get("proactive.enabled"))
        self.assertEqual(settings.get("quiet.start"), "22:30")
        settings.set_value("proactive.enabled", "on")
        self.assertTrue(settings.get("proactive.enabled"))
        self.assertEqual(settings.set_value("quiet.start", "7:05"), "07:05")
        self.assertEqual(settings.set_value("voice.speed", "1.2"), 1.2)
        for key, bad in [("quiet.start", "25:00"), ("notify.mode", "carrier pigeon"),
                         ("proactive.max_per_day", "lots"), ("memory.ask_before_saving", "maybe")]:
            with self.assertRaises(ValueError):
                settings.set_value(key, bad)
        with self.assertRaises(KeyError):
            settings.get("nope.nothing")
        settings.reset("proactive.enabled")
        self.assertFalse(settings.get("proactive.enabled"))

    def test_privacy_settings_flagged_and_off_by_default(self):
        import settings
        for k in ("camera.enabled", "screen.enabled", "awareness.enabled", "voice.enabled"):
            self.assertTrue(settings.is_sensitive(k))
            self.assertFalse(settings.get(k))


if __name__ == "__main__":
    unittest.main()
