"""Smoke test of the desktop window's LOGIC using a stand-in for Tkinter (the sandbox has no display). It catches
typos, wrong names and broken handlers. It cannot show how the window LOOKS: check that on your laptop."""
from . import _env  # noqa: F401
import asyncio
import sys
import threading
import types
import unittest
from unittest import mock

import db
import memory
import settings
import vision
from .helpers import clean_db


class LoopThread:
    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()

    def run(self, coro, timeout=3):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)


class UICase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lt = LoopThread()

    def setUp(self):
        clean_db()
        db.execute("DELETE FROM memories")
        self.tk = mock.MagicMock()
        patcher = mock.patch.dict(sys.modules, {"tkinter": self.tk, "keyboard": None, "pystray": None})
        patcher.start()
        self.addCleanup(patcher.stop)
        from channels.desktop import DesktopApp
        self.replies = []

        class Agent:
            async def run(s, text, chan):
                self.replies.append(text)
                return "pong"
        self.stop = asyncio.Event() if False else mock.MagicMock()
        self.app = DesktopApp(Agent(), self.lt.loop, self.stop, voice_trigger=lambda: None)
        self.app.build()
        self.app.mb = mock.MagicMock()
        self.app.sd = mock.MagicMock()

    def tree_values(self, tree):
        return [c.kwargs["values"] if c.kwargs else c.args[2] for c in tree.insert.call_args_list]


class TestBuildAndStatus(UICase):
    def test_builds_all_tabs_and_settings_form(self):
        self.assertEqual(set(self.app.tabs), {"Chat", "Tasks", "Reminders", "Projects", "Memory", "Settings"})
        self.assertEqual(set(self.app.setting_vars), set(settings.SCHEMA))      # every setting has a control

    def test_status_bar_always_tells_the_truth(self):
        self.assertIn("camera, microphone and screen are off", self.app.status_text())
        vision.STATE["camera"] = True
        try:
            self.assertIn("CAMERA ACTIVE", self.app.status_text())
        finally:
            vision.STATE["camera"] = False
        settings.set_value("voice.enabled", "on")
        settings.set_value("conversation.save", "off")
        settings.set_value("llm.local_only", "on")
        text = self.app.status_text()
        for needle in ("voice on", "incognito", "local models only"):
            self.assertIn(needle, text)


class TestTabs(UICase):
    def test_refresh_shows_data(self):
        from tools.tasks_tools import add_task
        from tools.reminders import create_reminder
        add_task("Write essay", "tomorrow", "high")
        create_reminder("ring mum", "in 3 hours")
        memory.add("Likes jazz", "preference")
        self.app.refresh_all()
        self.assertIn("Write essay", str(self.tree_values(self.app.tasks_tree)))
        self.assertIn("ring mum", str(self.tree_values(self.app.rem_tree)))
        self.assertIn("Likes jazz", str(self.tree_values(self.app.mem_tree)))

    def test_buttons(self):
        from tools.tasks_tools import add_task
        self.app.sd.askstring.side_effect = ["Revise networking", "tomorrow"]
        self.app.add_task()
        self.assertEqual(db.rows("SELECT title FROM tasks")[0]["title"], "Revise networking")
        self.app.sd.askstring.side_effect = ["Bad task", "at 5"]                       # ambiguous: user is told, nothing saved
        self.app.add_task()
        self.assertEqual(db.rows("SELECT COUNT(*) c FROM tasks")[0]["c"], 1)
        self.assertIn("NEEDS CLARIFICATION", self.app.mb.showwarning.call_args.args[1])
        tid = db.rows("SELECT id FROM tasks")[0]["id"]
        self.app.tasks_tree.selection.return_value = ("x",)
        self.app.tasks_tree.item.return_value = {"values": [tid, "Revise networking"]}
        self.app.done_task()
        self.assertEqual(db.rows("SELECT status FROM tasks")[0]["status"], "done")
        self.app.tasks_tree.selection.return_value = ()                               # nothing selected: friendly message
        self.app.done_task()
        self.assertIn("Select a row", self.app.mb.showinfo.call_args.args[1])

    def test_memory_buttons(self):
        self.app.sd.askstring.side_effect = ["I study Computer Science", "profile"]
        self.app.add_memory()
        row = db.rows("SELECT * FROM memories")[0]
        self.assertEqual((row["category"], row["source"]), ("profile", "user"))
        self.app.sd.askstring.side_effect = ["I study Computer Science", "profile"]    # duplicate is refused
        self.app.add_memory()
        self.assertEqual(db.rows("SELECT COUNT(*) c FROM memories")[0]["c"], 1)
        self.app.mem_tree.selection.return_value = ("x",)
        self.app.mem_tree.item.return_value = {"values": [row["id"]]}
        self.app.sd.askstring.side_effect = ["I study Maths"]
        self.app.edit_memory()
        self.assertEqual(memory.get(row["id"])["text"], "I study Maths")
        self.app.mb.askyesno.return_value = False                                      # declined: kept
        self.app.forget_memory()
        self.assertIsNotNone(memory.get(row["id"]))
        self.app.mb.askyesno.return_value = True
        self.app.forget_memory()
        self.assertIsNone(memory.get(row["id"]))


class TestSettingsTab(UICase):
    def set_var(self, key, value):
        self.app.setting_vars[key] = (types.SimpleNamespace(get=lambda: value), self.app.setting_vars[key][1])

    def test_save_validates_and_confirms_privacy_changes(self):
        self.set_var("quiet.start", "23:15")
        self.set_var("camera.enabled", True)
        self.app.mb.askyesno.return_value = False
        self.app.save_settings()
        self.assertEqual(settings.get("quiet.start"), "23:15")                         # normal setting saved
        self.assertFalse(settings.get("camera.enabled"))                               # privacy setting needed a yes
        self.app.mb.askyesno.return_value = True
        self.app.save_settings()
        self.assertTrue(settings.get("camera.enabled"))
        self.set_var("quiet.end", "99:99")
        self.app.save_settings()
        self.assertEqual(settings.get("quiet.end"), "08:00")                           # invalid value rejected
        self.assertIn("quiet.end", self.app.mb.showinfo.call_args.args[1])


class TestThreadingBridge(UICase):
    def test_approval_dialog_round_trip(self):
        self.app.mb.askyesno.return_value = True
        self.app.root.after = lambda *a, **k: None
        result = {}

        def ask():
            result["ok"] = self.lt.run(self.app.channel.confirm("Delete notes.txt?"))
        t = threading.Thread(target=ask)
        t.start()
        for _ in range(50):
            threading.Event().wait(0.02)
            if not self.app.q.empty():
                break
        self.app._poll()
        t.join(3)
        self.assertTrue(result["ok"])
        self.assertIn("Delete notes.txt?", self.app.mb.askyesno.call_args.args[1])

    def test_sending_a_message_and_reply_arrive(self):
        self.app.root.after = lambda *a, **k: None
        self.app.entry.get.return_value = "hello aria"
        self.app.send()
        for _ in range(50):
            threading.Event().wait(0.02)
            if self.app.q.qsize() >= 2:
                break
        self.app._poll()
        self.assertEqual(self.replies, ["hello aria"])
        said = " ".join(str(c) for c in self.app.log.insert.call_args_list)
        self.assertIn("pong", said)

    def test_voice_errors_are_shown_in_chat(self):
        self.app.root.after = lambda *a, **k: None
        self.app.voice_status("error", "Microphone problem: no device")
        self.app._poll()
        self.assertIn("Microphone problem", " ".join(str(c) for c in self.app.log.insert.call_args_list))


if __name__ == "__main__":
    unittest.main()
