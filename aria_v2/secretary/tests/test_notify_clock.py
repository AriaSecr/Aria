from . import _env  # noqa: F401
import asyncio
import subprocess
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import db
import notify
import scheduler
import settings
from .helpers import clean_db


class TestNotifyRouting(unittest.TestCase):
    def setUp(self):
        clean_db()
        self.got = {"desktop": [], "voice": [], "telegram": []}
        notify.sinks.clear()
        for name in self.got:
            notify.register(self.sink(name), name)
        p = mock.patch.object(notify, "_toast", lambda text: self.got.setdefault("toast", []).append(text))
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(notify.sinks.clear)

    def sink(self, name):
        async def fn(text):
            self.got[name].append(text)
        return fn

    def send(self, text="hello"):
        asyncio.run(notify.broadcast(text))

    def test_modes(self):
        self.send("a")                                                  # default: desktop (+ telegram)
        self.assertEqual((self.got["desktop"], self.got["voice"], self.got["telegram"]), (["a"], [], ["a"]))
        settings.set_value("notify.mode", "voice")
        self.send("b")
        self.assertEqual((self.got["desktop"], self.got["voice"]), (["a"], ["b"]))
        settings.set_value("notify.mode", "both")
        self.send("c")
        self.assertEqual((self.got["desktop"], self.got["voice"]), (["a", "c"], ["b", "c"]))

    def test_telegram_switch_and_voice_fallback(self):
        settings.set_value("notify.telegram", "off")
        self.send("a")
        self.assertEqual(self.got["telegram"], [])
        notify.sinks.pop("voice")
        settings.set_value("notify.mode", "voice")
        self.send("b")
        self.assertEqual(self.got["desktop"], ["a", "b"])               # voice requested but unavailable: never lose it

    def test_one_broken_sink_doesnt_stop_the_others(self):
        async def broken(text):
            raise RuntimeError("telegram is down")
        notify.register(broken, "telegram")
        self.send("still arrives")
        self.assertEqual(self.got["desktop"], ["still arrives"])


class TestLiveClock(unittest.TestCase):
    def test_background_loop_fires_a_due_reminder_once(self):
        clean_db()
        notify.sinks.clear()
        got = []

        async def sink(text):
            got.append(text)
        notify.register(sink, "desktop")
        db.execute("INSERT INTO reminders(text, due, category) VALUES (?,?, 'reminder')",
                   ("stand up", (datetime.now().astimezone() - timedelta(seconds=2)).isoformat()))

        async def scenario():
            stop = asyncio.Event()
            with mock.patch.object(notify, "_toast", lambda t: None):
                task = asyncio.create_task(scheduler.run(stop, interval=0.05))
                await asyncio.sleep(0.4)
                stop.set()
                await asyncio.wait_for(task, 2)                          # the loop exits cleanly when asked
        asyncio.run(scenario())
        notify.sinks.clear()
        self.assertEqual(len(got), 1)
        self.assertIn("stand up", got[0])

    def test_a_bad_tick_does_not_kill_the_clock(self):
        calls = []

        async def flaky(now=None, deliver=None):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("database hiccup")

        async def scenario():
            stop = asyncio.Event()
            with mock.patch.object(scheduler, "tick", flaky):
                task = asyncio.create_task(scheduler.run(stop, interval=0.05))
                await asyncio.sleep(0.3)
                stop.set()
                await asyncio.wait_for(task, 2)
        asyncio.run(scenario())
        self.assertGreater(len(calls), 1)                                 # kept going after the error


class TestBenchmark(unittest.TestCase):
    def test_tokens_per_second_and_local_only(self):
        import benchmark
        fake = lambda url, payload: {"eval_count": 50, "eval_duration": 2_000_000_000}
        r = benchmark.ollama_speed("qwen2.5:3b", "http://localhost:11434", post=fake)
        self.assertEqual(r["tokens_per_second"], 25.0)
        with self.assertRaises(PermissionError):
            benchmark.ollama_speed("m", "http://example.com:11434", post=fake)
        self.assertIsNone(benchmark.free_ram_gb()) if __import__("os").name != "nt" else None


class TestLegacyConfigStillWorks(unittest.TestCase):
    def test_old_env_settings_load_without_providers_json(self):
        """Upgrading must not break an existing .env (one provider + optional Ollama fallback)."""
        import config as cfg
        import providers
        with mock.patch.object(cfg, "LLM_API_KEY", "fake-key"), mock.patch.object(cfg, "LLM_BASE_URL", "https://example.test/v1"), \
                mock.patch.object(cfg, "LLM_MODEL", "some-model"), mock.patch.object(cfg, "FALLBACK_BASE_URL", "http://localhost:11434/v1"), \
                mock.patch.object(cfg, "FALLBACK_MODEL", "qwen2.5:3b"), mock.patch.object(cfg, "ROOT", Path("/nonexistent")), \
                mock.patch.object(cfg, "DATA", Path("/nonexistent")):
            pool = providers.load(quiet=True)
        self.assertEqual([(p.name, p.model, p.local) for p in pool.providers],
                         [("primary", "some-model", False), ("local-fallback", "qwen2.5:3b", True)])
        self.assertNotIn("fake-key", str(pool.status()))                       # keys never exposed


class TestProviderFailoverScript(unittest.TestCase):
    def test_failover_checks_pass(self):
        """Runs tests/legacy_provider_checks.py (rate limits, bad keys, outages, context fitting, and a provider
        dying in the middle of a task) in its own process with a throwaway data folder."""
        import os
        import tempfile
        env = dict(os.environ, SECRETARY_HOME=tempfile.mkdtemp(), PYTHONDONTWRITEBYTECODE="1")
        script = Path(__file__).parent / "legacy_provider_checks.py"
        r = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, env=env, cwd=str(script.parent.parent))
        self.assertEqual(r.returncode, 0, r.stdout[-1500:] + r.stderr[-1500:])
        self.assertIn("ALL PASSED", r.stdout)


if __name__ == "__main__":
    unittest.main()
