from . import _env  # noqa: F401
import asyncio
import json
import unittest
from datetime import datetime, timedelta

import db
import settings
from .helpers import clean_db, run_tool


def now():
    return datetime.now().astimezone()


def iso(dt):
    return dt.replace(microsecond=0).isoformat()


def count(table):
    return db.rows(f"SELECT COUNT(*) c FROM {table}")[0]["c"]


class TestTasks(unittest.TestCase):
    def setUp(self):
        clean_db()

    def test_add_with_natural_date_and_reminder(self):
        out, _ = run_tool("add_task", {"title": "Finish coursework", "due": "tomorrow at 5pm", "priority": "high",
                                       "remind_minutes_before": 60})
        self.assertIn("Added task #", out)
        self.assertIn("Reminder set", out)
        t = db.rows("SELECT * FROM tasks")[0]
        self.assertEqual((t["priority"], t["due_has_time"]), ("high", 1))
        rem = db.rows("SELECT * FROM reminders WHERE task_id=?", (t["id"],))[0]
        self.assertEqual((datetime.fromisoformat(t["due"]) - datetime.fromisoformat(rem["due"])), timedelta(minutes=60))

    def test_ambiguous_dates_create_nothing_and_ask(self):
        for bad in ("at 5", "banana"):
            out, _ = run_tool("add_task", {"title": "x", "due": bad})
            self.assertIn("NEEDS CLARIFICATION", out)
        self.assertEqual(count("tasks"), 0)
        out, _ = run_tool("add_task", {"title": "Submit essay", "due": "tomorrow", "remind_minutes_before": 60})
        self.assertIn("NEEDS CLARIFICATION", out)                     # date-only deadline: doesn't invent a time
        self.assertEqual(count("reminders"), 0)

    def test_validation(self):
        self.assertIn("priority must be", run_tool("add_task", {"title": "x", "priority": "urgent!!"})[0])
        self.assertIn("needs a title", run_tool("add_task", {"title": "   "})[0])
        self.assertIn("No project matches", run_tool("add_task", {"title": "x", "project": "ghost"})[0])

    def test_move_later_counts_as_postponing_and_shifts_reminders(self):
        due = (now() + timedelta(days=1)).replace(microsecond=0)
        run_tool("add_task", {"title": "Write report", "due": iso(due), "remind_minutes_before": 30})
        tid = db.rows("SELECT id FROM tasks")[0]["id"]
        new_due = due + timedelta(days=2)
        out, _ = run_tool("update_task", {"task_id": tid, "due": iso(new_due)})
        self.assertIn("pushed back 1x", out)
        self.assertIn("Linked reminder", out)
        rem = db.rows("SELECT due FROM reminders WHERE task_id=?", (tid,))[0]["due"]
        self.assertEqual(datetime.fromisoformat(rem), new_due - timedelta(minutes=30))
        run_tool("update_task", {"task_id": tid, "due": iso(due)})     # moving EARLIER is not postponing
        self.assertEqual(db.rows("SELECT postponed_count FROM tasks")[0]["postponed_count"], 1)
        out, _ = run_tool("update_task", {"task_id": tid, "due": "at 5"})
        self.assertIn("NEEDS CLARIFICATION", out)                      # unclear: nothing changed
        self.assertEqual(datetime.fromisoformat(db.rows("SELECT due FROM tasks")[0]["due"]), due)

    def test_views_complete_cancel_and_putting_off(self):
        run_tool("add_task", {"title": "Overdue one", "due": iso(now() - timedelta(days=3))})
        run_tool("add_task", {"title": "Later one", "due": iso(now() + timedelta(days=3))})
        run_tool("add_task", {"title": "No date"})
        ids = {r["title"]: r["id"] for r in db.rows("SELECT id, title FROM tasks")}
        self.assertIn("Overdue one", run_tool("list_tasks", {"view": "overdue"})[0])
        self.assertNotIn("Later one", run_tool("list_tasks", {"view": "overdue"})[0])
        self.assertIn("Later one", run_tool("list_tasks", {"view": "upcoming"})[0])
        self.assertIn("Overdue one", run_tool("what_am_i_putting_off", {})[0])
        self.assertIn("view must be", run_tool("list_tasks", {"view": "nonsense"})[0])
        run_tool("complete_task", {"task_id": ids["Overdue one"]})
        self.assertNotIn("Overdue one", run_tool("list_tasks", {"view": "open"})[0])
        self.assertIn("Overdue one", run_tool("list_tasks", {"view": "done"})[0])
        run_tool("cancel_task", {"task_id": ids["No date"]})
        self.assertNotIn("No date", run_tool("list_tasks", {"view": "open"})[0])
        self.assertIn("No task with that id", run_tool("complete_task", {"task_id": 9999})[0])

    def test_reminder_tools_snooze_and_cancel(self):
        out, _ = run_tool("create_reminder", {"text": "ring mum", "when": "in 2 hours"})
        self.assertIn("Reminder #", out)
        self.assertIn("NEEDS CLARIFICATION", run_tool("create_reminder", {"text": "x", "when": "friday at 5"})[0])
        self.assertIn("past", run_tool("create_reminder", {"text": "x", "when": "2020-01-01T10:00:00"})[0])
        self.assertIn("repeat must be", run_tool("create_reminder", {"text": "x", "when": "in 1 hour", "repeat": "hourly"})[0])
        rid = db.rows("SELECT id FROM reminders")[0]["id"]
        db.execute("UPDATE reminders SET done=1 WHERE id=?", (rid,))      # as if it just fired
        run_tool("snooze_reminder", {"reminder_id": rid, "minutes": 15})
        r = db.rows("SELECT * FROM reminders WHERE id=?", (rid,))[0]
        self.assertEqual((r["done"], r["snoozed_count"]), (0, 1))
        self.assertIn("ring mum", run_tool("list_reminders", {})[0])
        run_tool("cancel_reminder", {"reminder_id": rid})
        self.assertIn("No pending", run_tool("list_reminders", {})[0])


class TestProjectsFocusRoutines(unittest.TestCase):
    def setUp(self):
        clean_db()

    def test_project_lifecycle_and_continue(self):
        self.assertIn("Created", run_tool("create_project", {"name": "Backend coursework", "objective": "Build REST API"})[0])
        self.assertIn("already exists", run_tool("create_project", {"name": "backend COURSEWORK"})[0])
        run_tool("create_project", {"name": "Backend experiments"})
        self.assertIn("matches several", run_tool("update_project", {"name": "backend", "status": "paused"})[0])
        run_tool("update_project", {"name": "coursework", "summary": "API skeleton done", "next_steps": "Add auth",
                                    "add_decision": "Use SQLite", "add_problem": "CORS errors", "add_file": "app/main.py"})
        run_tool("add_task", {"title": "Write auth tests", "project": "coursework"})
        ctx = run_tool("project_context", {"name": "coursework"})[0]
        for needle in ("API skeleton done", "Add auth", "Use SQLite", "CORS errors", "app/main.py", "Write auth tests"):
            self.assertIn(needle, ctx)
        self.assertIn("Several active", run_tool("project_context", {})[0])
        run_tool("update_project", {"name": "experiments", "status": "archived"})
        self.assertIn("Backend coursework", run_tool("project_context", {})[0])     # now only one active
        self.assertIn("status must be", run_tool("update_project", {"name": "coursework", "status": "dead"})[0])

    def test_focus_session(self):
        run_tool("add_task", {"title": "Revise networking"})
        tid = db.rows("SELECT id FROM tasks")[0]["id"]
        self.assertIn("Focus session started", run_tool("start_focus", {"task": str(tid), "minutes": 25})[0])
        self.assertEqual(db.rows("SELECT status FROM tasks")[0]["status"], "doing")
        self.assertIn("already running", run_tool("start_focus", {"task": "other"})[0])
        self.assertIn("min left", run_tool("focus_status", {})[0])
        self.assertIn("ticked off", run_tool("end_focus", {"completed": True})[0])
        self.assertEqual(db.rows("SELECT status FROM tasks")[0]["status"], "done")
        self.assertIn("No focus session", run_tool("focus_status", {})[0])
        self.assertIn("between 1 and 240", run_tool("start_focus", {"task": "x", "minutes": 9999})[0])

    def test_routines(self):
        self.assertIn("NEEDS CLARIFICATION", run_tool("add_routine", {"name": "Gym", "time": "7:30"})[0])
        self.assertIn("days must be", run_tool("add_routine", {"name": "Gym", "time": "7:30am", "days": "funday"})[0])
        self.assertIn("added", run_tool("add_routine", {"name": "Gym", "time": "7:30am", "days": "mon,wed,fri"})[0])
        rid = db.rows("SELECT id FROM routines")[0]["id"]
        self.assertIn("07:30", run_tool("list_routines", {})[0])
        run_tool("set_routine_enabled", {"routine_id": rid, "enabled": False})
        self.assertIn("[paused]", run_tool("list_routines", {})[0])
        run_tool("update_routine", {"routine_id": rid, "time": "19:00"})
        self.assertIn("19:00", run_tool("list_routines", {})[0])
        out, prompts = run_tool("remove_routine", {"routine_id": rid}, approve=False)
        self.assertIn("DECLINED", out)
        self.assertEqual(count("routines"), 1)                          # deleting needs approval
        run_tool("remove_routine", {"routine_id": rid}, approve=True)
        self.assertEqual(count("routines"), 0)


class TestSettingsAndPermissions(unittest.TestCase):
    def setUp(self):
        clean_db()

    def test_change_settings_and_privacy_confirmation(self):
        out, prompts = run_tool("change_setting", {"key": "quiet.start", "value": "23:00"})
        self.assertIn("now 23:00", out)
        self.assertEqual(prompts, [])
        out, prompts = run_tool("change_setting", {"key": "camera.enabled", "value": "on"}, approve=False)
        self.assertIn("DECLINED", out)
        self.assertFalse(settings.get("camera.enabled"))                # privacy setting NOT changed without a yes
        self.assertIn("camera.enabled", prompts[0])
        out, _ = run_tool("change_setting", {"key": "camera.enabled", "value": "on"}, approve=True)
        self.assertTrue(settings.get("camera.enabled"))
        run_tool("reset_setting", {"key": "camera.enabled"}, approve=True)
        self.assertFalse(settings.get("camera.enabled"))
        self.assertIn("ERROR", run_tool("change_setting", {"key": "quiet.start", "value": "99:99"})[0])
        self.assertIn("unknown setting", run_tool("change_setting", {"key": "made.up", "value": "1"})[0])
        self.assertIn("quiet.start", run_tool("show_settings", {"prefix": "quiet"})[0])

    def test_user_can_force_confirmation_on_any_tool(self):
        out, prompts = run_tool("list_tasks", {})
        self.assertEqual(prompts, [])
        settings.set_value("confirm.extra_tools", "list_tasks, cancel_task")
        out, prompts = run_tool("list_tasks", {}, approve=False)
        self.assertIn("DECLINED", out)
        self.assertEqual(len(prompts), 1)

    def test_private_tools_never_written_to_audit_log(self):
        from registry import tool, AUTO
        import config as cfg

        @tool("test", AUTO, desc="private test tool", private=True)
        def private_probe(secret: str):
            return "RESULT-SHOULD-NOT-BE-LOGGED"
        run_tool("private_probe", {"secret": "ARG-SHOULD-NOT-BE-LOGGED"})
        log = (cfg.DATA / "audit.log").read_text(encoding="utf-8")
        self.assertIn("private_probe", log)
        self.assertNotIn("SHOULD-NOT-BE-LOGGED", log)

    def test_local_only_mode_blocks_cloud_providers(self):
        import types
        import providers as P

        class Fake:
            def __init__(self):
                self.calls = 0
                self.chat = types.SimpleNamespace(completions=self)

            async def create(self, **kw):
                self.calls += 1
                return types.SimpleNamespace(choices=[types.SimpleNamespace(message=types.SimpleNamespace(content="ok", tool_calls=None))])
        cloud, local = P.Provider("cloud", "https://api.example.com/v1", "m", "k"), P.Provider("ollama", "http://localhost:11434/v1", "m", "k")
        cloud._client, local._client = Fake(), Fake()
        self.assertTrue(local.local and not cloud.local)                 # localhost detected automatically
        pool = P.ProviderPool([cloud, local])
        settings.set_value("llm.local_only", "on")
        asyncio.run(pool.complete([{"role": "user", "content": "hi"}]))
        self.assertEqual((cloud._client.calls, local._client.calls), (0, 1))
        pool2 = P.ProviderPool([cloud])
        with self.assertRaises(P.AllProvidersFailed):
            asyncio.run(pool2.complete([{"role": "user", "content": "hi"}]))
        self.assertEqual(cloud._client.calls, 0)                          # nothing left the laptop
        settings.reset("llm.local_only")


if __name__ == "__main__":
    unittest.main()
