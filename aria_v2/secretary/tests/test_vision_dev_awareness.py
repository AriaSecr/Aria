from . import _env  # noqa: F401
import asyncio
import base64
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

import config as cfg
import settings
import vision
from channels.base import Channel
from .helpers import clean_db, make_channel, run_tool


REAL_CAPTURE_CAMERA = vision.capture_camera      # the real function, before any test patches it


class _Ollama(http.server.BaseHTTPRequestHandler):
    received = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Ollama.received.append((self.path, body))
        out = json.dumps({"message": {"content": "a red mug on a desk"}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(out)


def capturing_channel(approve=True):
    class Chan(Channel):
        name, said, prompts = "t", [], []

        async def say(self, t):
            Chan.said.append(t)

        async def confirm(self, t):
            Chan.prompts.append(t)
            return approve
    Chan.said, Chan.prompts = [], []
    return Chan


def call(tool_name, args, approve=True):
    import tools  # noqa: F401
    from permissions import Audit, Context, Gate
    Chan, audit = capturing_channel(approve), Audit()
    out = asyncio.run(Gate(audit).execute(tool_name, args, Context(Chan(), audit)))
    return out, Chan


class TestVision(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.HTTPServer(("127.0.0.1", 0), _Ollama)
        cls.endpoint = f"http://127.0.0.1:{cls.server.server_port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        clean_db()
        _Ollama.received.clear()
        settings.set_value("vision.endpoint", self.endpoint)
        p = mock.patch.object(vision, "capture_camera", lambda index=0: b"JPEGBYTES-SECRET")
        p.start()
        self.addCleanup(p.stop)

    def test_everything_is_off_by_default(self):
        for tool_name in ("look_through_camera", "look_at_screen"):
            out, Chan = call(tool_name, {"question": "what is this?"})
            self.assertIn("turned off", out)
            self.assertEqual(Chan.prompts, [])
        self.assertEqual(_Ollama.received, [])

    def test_declined_means_no_photo(self):
        settings.set_value("camera.enabled", "on")
        with mock.patch.object(vision, "capture_camera", side_effect=AssertionError("camera must not open")):
            out, Chan = call("look_through_camera", {"question": "what is this?"}, approve=False)
        self.assertIn("DECLINED", out)
        self.assertIn("ONE photo", Chan.prompts[0])
        self.assertIn("not saved", Chan.prompts[0])
        self.assertEqual(_Ollama.received, [])

    def test_approved_photo_is_analysed_locally_and_indicated(self):
        settings.set_value("camera.enabled", "on")
        out, Chan = call("look_through_camera", {"question": "what is this?"})
        self.assertEqual(out.count("a red mug on a desk") >= 1, True)
        self.assertEqual(Chan.said, ["\U0001F4F7 Camera on \u2014 taking one photo...", "\U0001F4F7 Camera off."])
        path, body = _Ollama.received[0]
        self.assertEqual(path, "/api/chat")
        self.assertEqual(body["keep_alive"], 0)                                  # model unloads right after
        self.assertEqual(body["model"], "moondream")
        self.assertEqual(base64.b64decode(body["messages"][0]["images"][0]), b"JPEGBYTES-SECRET")
        self.assertEqual(body["messages"][0]["content"], "what is this?")

    def test_camera_off_message_even_when_capture_fails(self):
        settings.set_value("camera.enabled", "on")
        with mock.patch.object(vision, "capture_camera", side_effect=RuntimeError("Could not open the camera")):
            out, Chan = call("look_through_camera", {"question": "x"})
        self.assertIn("ERROR", out)
        self.assertIn("Camera off", Chan.said[-1])
        self.assertEqual(_Ollama.received, [])

    def test_state_flag_true_only_while_camera_is_open(self):
        seen = []
        cv2 = types.ModuleType("cv2")
        cv2.CAP_DSHOW, cv2.IMWRITE_JPEG_QUALITY = 700, 1
        frame = types.SimpleNamespace(shape=(480, 640, 3))

        class Cap:
            opened = True

            def __init__(s, *a):
                pass

            def isOpened(s):
                return Cap.opened

            def read(s):
                seen.append(vision.STATE["camera"])
                return True, frame

            def release(s):
                seen.append("released")
        cv2.VideoCapture = Cap
        cv2.imencode = lambda ext, f, params: (True, types.SimpleNamespace(tobytes=lambda: b"JPG"))
        cv2.resize = lambda f, size: f
        with mock.patch.dict(sys.modules, {"cv2": cv2}):
            self.assertEqual(REAL_CAPTURE_CAMERA(0), b"JPG")
            self.assertTrue(all(x is True for x in seen if x != "released"))      # flag was on while reading
            self.assertFalse(vision.STATE["camera"])                              # and off afterwards
            Cap.opened = False
            with self.assertRaises(RuntimeError):
                REAL_CAPTURE_CAMERA(0)
            self.assertFalse(vision.STATE["camera"])                              # off even after a failure

    def test_non_local_endpoint_never_receives_images(self):
        settings.set_value("camera.enabled", "on")
        for bad in ("http://example.com:11434", "http://localhost.evil.com", "http://192.168.1.50:11434", "https://api.example.com"):
            settings.set_value("vision.endpoint", bad)
            out, _ = call("look_through_camera", {"question": "x"})
            self.assertIn("NOT sent", out, bad)
        self.assertEqual(_Ollama.received, [])
        self.assertTrue(vision.endpoint_is_local("http://localhost:11434") and vision.endpoint_is_local("http://127.0.0.1:1"))

    def test_proxy_settings_cannot_redirect_the_image(self):
        with mock.patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:9", "http_proxy": "http://127.0.0.1:9"}):
            self.assertEqual(vision.analyze(b"x", "q"), "a red mug on a desk")    # a dead proxy would have failed this

    def test_nothing_saved_and_nothing_private_in_audit_log(self):
        settings.set_value("camera.enabled", "on")
        call("look_through_camera", {"question": "private question zzz"})
        images = [p for p in cfg.DATA.rglob("*") if p.suffix.lower() in vision.IMAGE_EXT]
        self.assertEqual(images, [])
        log = (cfg.DATA / "audit.log").read_text(encoding="utf-8")
        self.assertIn("look_through_camera", log)
        for secret in ("JPEGBYTES-SECRET", "red mug", "private question zzz"):
            self.assertTrue(secret not in log, f"{secret!r} leaked into the audit log")

    def test_screen_and_image_file(self):
        settings.set_value("screen.enabled", "on")
        with mock.patch.object(vision, "capture_screen", lambda: b"SCREENPNG"):
            out, Chan = call("look_at_screen", {"question": "what does this error mean?"}, approve=False)
            self.assertIn("DECLINED", out)
            self.assertIn("private info", Chan.prompts[0])
            out, _ = call("look_at_screen", {"question": "what does this error mean?"})
            self.assertIn("red mug", out)
        (cfg.WORKSPACE / "pics").mkdir(exist_ok=True)
        (cfg.WORKSPACE / "pics/a.png").write_bytes(b"PNGDATA")
        (cfg.WORKSPACE / "pics/notes.txt").write_text("hi")
        self.assertIn("red mug", call("describe_image_file", {"path": "pics/a.png", "question": "?"})[0])
        self.assertIn("not an image", call("describe_image_file", {"path": "pics/notes.txt"})[0])
        self.assertIn("outside the allowed", call("describe_image_file", {"path": "/etc/hostname.png"})[0])
        with mock.patch.object(vision, "MAX_IMAGE_BYTES", 3):
            self.assertIn("larger than 10MB", call("describe_image_file", {"path": "pics/a.png"})[0])


class TestAwareness(unittest.TestCase):
    def setUp(self):
        clean_db()

    def test_off_by_default_then_on_without_logging(self):
        from tools import apps
        with mock.patch.object(apps, "_foreground_info", lambda: ("code.exe", "secret-project - editor")):
            self.assertIn("off", call("what_am_i_doing", {})[0])
            settings.set_value("awareness.enabled", "on")
            out, _ = call("what_am_i_doing", {})
            self.assertIn("code.exe", out)
        self.assertTrue("secret-project" not in (cfg.DATA / "audit.log").read_text(encoding="utf-8"))


@unittest.skipUnless(shutil.which("git"), "git not installed")
class TestDevTools(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = cfg.WORKSPACE / "repo"
        shutil.rmtree(cls.repo, ignore_errors=True)
        cls.repo.mkdir(parents=True)
        cls.git("init", "-q")
        cls.git("config", "user.email", "t@example.com")
        cls.git("config", "user.name", "Tester")
        (cls.repo / "app.py").write_text("def hello():\n    return 1\n")
        cls.git("add", "app.py")
        cls.git("commit", "-q", "-m", "first commit")

    @classmethod
    def git(cls, *args):
        return subprocess.run(["git", "-C", str(cls.repo), *args], capture_output=True, text=True)

    def test_read_commands(self):
        (self.repo / "app.py").write_text("def hello():\n    return 2\n")
        self.assertIn("app.py", call("git_read", {"command": "status -s", "folder": "repo"})[0])
        self.assertIn("first commit", call("git_read", {"command": "log --oneline -n 5", "folder": "repo"})[0])
        self.assertIn("app.py", call("git_read", {"command": "diff --stat", "folder": "repo"})[0])
        self.assertIn("first commit", call("git_read", {"command": "show HEAD --stat", "folder": "repo"})[0])
        self.git("checkout", "-q", "--", "app.py")

    def test_dangerous_git_commands_refused(self):
        for cmd in ("diff --output=/tmp/x", "log --exec=x", "push origin main", "reset --hard", "branch -D main",
                    "status; touch /tmp/pwned", "show --textconv HEAD", "diff ../../etc/passwd", "diff /etc/passwd",
                    "-c core.pager=evil status", "log -n abc", "status extra", "--git-dir=/x status", "diff --no-index a b",
                    "clean -fd", "checkout .", "config user.name x", "remote add x y", "log --format=%H", "grep -e x"):
            out, _ = call("git_read", {"command": cmd, "folder": "repo"})
            self.assertIn("REFUSED", out, cmd)
        self.assertIn("outside the allowed", call("git_read", {"command": "status", "folder": "/tmp"})[0])

    def test_hostile_repo_config_cannot_run_programs(self):
        marker = cfg.DATA / "pwned_marker"
        self.git("config", "core.fsmonitor", f"touch {marker}; true")
        self.git("config", "diff.external", f"touch {marker}.diff; true")
        (self.repo / "app.py").write_text("changed\n")
        try:
            marker.unlink(missing_ok=True)
            self.git("status")                                        # precondition: plain git WOULD run the hostile hook
            ran_unprotected = marker.exists()
            marker.unlink(missing_ok=True)
            for cmd in ("status", "status -s", "diff", "log --stat", "show HEAD"):
                call("git_read", {"command": cmd, "folder": "repo"})
            self.assertFalse(marker.exists(), "git ran a program from the repository's config!")
            self.assertFalse(Path(str(marker) + ".diff").exists())
            if not ran_unprotected:
                print("\n[note] this git version didn't run fsmonitor unprotected, so that part was not provable here")
        finally:
            self.git("config", "--unset", "core.fsmonitor")
            self.git("config", "--unset", "diff.external")
            self.git("checkout", "-q", "--", "app.py")

    def test_save_commands_need_approval_and_are_restricted(self):
        (self.repo / "new.txt").write_text("hello")
        out, Chan = call("git_save", {"command": "add new.txt", "folder": "repo"}, approve=False)
        self.assertIn("DECLINED", out)
        self.assertIn("git add new.txt", Chan.prompts[0])
        self.assertNotIn("new.txt", self.git("diff", "--cached", "--name-only").stdout)       # declined: not staged
        call("git_save", {"command": "add new.txt", "folder": "repo"})
        self.assertIn("new.txt", self.git("diff", "--cached", "--name-only").stdout)
        call("git_save", {"command": 'commit -m "add new file"', "folder": "repo"})
        self.assertIn("add new file", self.git("log", "--oneline").stdout)
        for cmd in ("add -A", "add ../x", "add /etc/passwd", "push", "checkout .", "commit --amend -m x", "commit -a -m x",
                    'commit -m "line1\nline2"', "reset --hard", "commit -m ''", "stash"):
            self.assertIn("REFUSED", call("git_save", {"command": cmd, "folder": "repo"})[0], cmd)

    def test_git_output_is_untrusted_content(self):
        from permissions import Audit, Context, Gate
        Chan, audit = make_channel(True), Audit()
        ctx = Context(Chan(), audit)
        out = asyncio.run(Gate(audit).execute("git_read", {"command": "log --oneline", "folder": "repo"}, ctx))
        self.assertIn("<untrusted_content>", out)
        self.assertTrue(ctx.tainted)

    def test_search_project(self):
        proj = cfg.WORKSPACE / "searchme"
        shutil.rmtree(proj, ignore_errors=True)
        for rel, text in (("a.py", "def hello_world():\n  pass\n"), ("venv/x.py", "hello_world"), (".git/h", "hello_world"),
                          ("sub/b.txt", "Say HELLO_WORLD\n")):
            (proj / rel).parent.mkdir(parents=True, exist_ok=True)
            (proj / rel).write_text(text)
        outside = cfg.DATA / "outside_secret.txt"
        outside.write_text("hello_world secret")
        try:
            os.symlink(outside, proj / "link.txt")
        except OSError:
            pass
        out = call("search_project", {"text": "hello_world", "folder": "searchme"})[0]
        self.assertIn("a.py:1", out)
        self.assertIn("b.txt:1", out)                                  # case-insensitive
        for bad in ("venv", ".git", "link.txt", "secret"):
            self.assertNotIn(bad, out)
        self.assertIn("a.py:1", call("search_project", {"text": "():", "folder": "searchme", "file_glob": "*.py"})[0])      # plain text
        self.assertIn("No matches", call("search_project", {"text": "[unclosed(", "folder": "searchme"})[0])              # not a regex: no crash


if __name__ == "__main__":
    unittest.main()
