"""Tests the browser tools' decisions with a fake page (no real browser). They prove: ids map to the right
element, risky clicks ask with the exact form contents, credential fields are refused (even if the page lies
about them), and blocked redirects are caught. The JavaScript snippets themselves need a live browser to test."""
from . import _env  # noqa: F401
import asyncio
import unittest
from unittest import mock

from tools import browser
from .helpers import make_channel, run_tool

PAGE_URL = "http://93.184.216.34/book"


def sel(n):
    return f'[data-aria-id="{n}"]'


class FakeLocator:
    def __init__(self, page, selector):
        self.page, self.selector = page, selector

    @property
    def first(self):
        return self

    async def count(self):
        return 1 if self.selector in self.page.live else 0

    async def evaluate(self, js):
        info = self.page.live[self.selector]
        return info["form"] if js is browser.FORM_JS else info["live"]

    async def click(self, timeout=0):
        self.page.actions.append(("click", self.selector))
        if self.selector in self.page.redirect_on_click:
            self.page.url = self.page.redirect_on_click[self.selector]

    async def fill(self, text, timeout=0):
        self.page.actions.append(("fill", self.selector, text))

    async def select_option(self, **kw):
        self.page.actions.append(("select", self.selector, kw))


class FakeKeyboard:
    def __init__(self, page):
        self.page = page

    async def press(self, key):
        self.page.actions.append(("press", key))


class FakePage:
    def __init__(self):
        self.url, self.actions, self.redirect_on_click = PAGE_URL, [], {}
        self.keyboard = FakeKeyboard(self)
        self.active_info = None
        form = {"tag": "button", "type": "submit", "text": "Confirm booking", "inForm": True,
                "values": ["guest_name = Jane", "party = 2"], "nFields": 2, "submitText": "Confirm booking", "url": PAGE_URL}
        link = lambda text: {"tag": "a", "type": "", "text": text, "inForm": False, "values": [], "nFields": 0, "submitText": "", "url": PAGE_URL}
        field = lambda t: {"tag": "input", "type": t, "text": "", "inForm": True, "values": [], "nFields": 2, "submitText": "", "url": PAGE_URL}
        live = lambda tag, typ="", label="", name="": {"tag": tag, "type": typ, "label": label, "name": name, "elid": ""}
        self.live = {
            sel(1): {"form": link("Home"), "live": live("a")},
            sel(2): {"form": field("text"), "live": live("input", "text", "Guest name", "guest_name")},
            sel(3): {"form": field("password"), "live": live("input", "password")},
            sel(4): {"form": field("text"), "live": live("input", "text", "Card number")},
            sel(5): {"form": field("text"), "live": live("input", "password", "Notes")},     # snapshot will say 'Notes'
            sel(6): {"form": form, "live": live("button", "submit")},
            sel(7): {"form": link("Book now"), "live": live("a")},
            sel(8): {"form": link("About us"), "live": live("a")},
        }
        els = [(1, "a", "", "Home"), (2, "input", "text", "Guest name"), (3, "input", "password", ""),
               (4, "input", "text", "Card number"), (5, "input", "text", "Notes"), (6, "button", "submit", "Confirm booking"),
               (7, "a", "", "Book now"), (8, "a", "", "About us")]
        self.snapshot = {"url": self.url, "title": "Bookings", "elements": [
            {"id": i, "tag": t, "type": ty, "label": lb, "name": "", "elid": "", "extra": ""} for i, t, ty, lb in els]}

    def is_closed(self):
        return False

    def locator(self, selector):
        return FakeLocator(self, selector)

    async def wait_for_load_state(self, *a, **k):
        pass

    async def evaluate(self, js, arg=None):
        if js is browser.SNAP_JS:
            return self.snapshot
        if js is browser.FORM_JS:
            return self.active_info
        return "page text"

    async def evaluate_handle(self, expr):
        return object()

    async def goto(self, url, **k):
        self.actions.append(("goto", url))
        self.url = url


class BrowserCase(unittest.TestCase):
    def setUp(self):
        self.page = FakePage()
        browser._page = self.page

        async def fake_ensure():
            return self.page
        self.patches = [mock.patch.object(browser, "_ensure", fake_ensure),
                        mock.patch("asyncio.sleep", self._nosleep)]
        for p in self.patches:
            p.start()
        asyncio.run(browser._snapshot())      # populate the element table like browser_snapshot would

    @staticmethod
    async def _nosleep(*a, **k):
        return None

    def tearDown(self):
        for p in self.patches:
            p.stop()
        browser._page = None

    def clicks(self):
        return [a for a in self.page.actions if a[0] == "click"]


class TestElementMapping(BrowserCase):
    def test_ids_target_exactly_the_tagged_element(self):
        run_tool("browser_click", {"element_id": 8})
        run_tool("browser_type", {"element_id": 2, "text": "Jane"})
        self.assertEqual(self.page.actions, [("click", sel(8)), ("fill", sel(2), "Jane")])

    def test_stale_and_unknown_ids_are_errors_not_guesses(self):
        self.assertIn("unknown element id", run_tool("browser_click", {"element_id": 99})[0])
        del self.page.live[sel(8)]                                     # page changed after the snapshot
        self.assertIn("gone", run_tool("browser_click", {"element_id": 8})[0])
        self.assertEqual(self.page.actions, [])


class TestRiskyClicks(BrowserCase):
    def test_submit_asks_and_shows_exact_form_contents(self):
        out, prompts = run_tool("browser_click", {"element_id": 6}, approve=False)
        self.assertIn("DECLINED", out)
        self.assertEqual(self.clicks(), [])                              # declined: nothing was clicked
        for needle in ("Confirm booking", "guest_name = Jane", "party = 2", PAGE_URL):
            self.assertIn(needle, prompts[0])
        run_tool("browser_click", {"element_id": 6}, approve=True)
        self.assertEqual(self.clicks(), [("click", sel(6))])

    def test_risky_words_on_a_link_ask_but_normal_links_do_not(self):
        _, prompts = run_tool("browser_click", {"element_id": 7}, approve=False)   # "Book now"
        self.assertEqual(len(prompts), 1)
        _, prompts = run_tool("browser_click", {"element_id": 1})                  # "Home"
        self.assertEqual(prompts, [])

    def test_enter_asks_only_in_multi_field_forms(self):
        self.page.active_info = {"tag": "input", "type": "text", "text": "", "inForm": True, "values": ["guest_name = Jane", "party = 2"],
                                 "nFields": 2, "submitText": "Go", "url": PAGE_URL}
        out, prompts = run_tool("browser_press", {"key": "Enter"}, approve=False)
        self.assertIn("DECLINED", out)
        self.assertIn("guest_name = Jane", prompts[0])
        self.assertNotIn(("press", "Enter"), self.page.actions)
        self.page.active_info = {"tag": "input", "type": "search", "text": "", "inForm": True, "values": ["q = pizza"],
                                 "nFields": 1, "submitText": "Search", "url": PAGE_URL}      # a search box
        out, prompts = run_tool("browser_press", {"key": "Enter"})
        self.assertEqual(prompts, [])
        self.assertIn(("press", "Enter"), self.page.actions)
        self.assertIn("key must be one of", run_tool("browser_press", {"key": "Delete"})[0])


class TestCredentialFields(BrowserCase):
    def test_password_card_and_lying_fields_refused(self):
        for eid in (3, 4, 5):          # password; "Card number"; and one the snapshot called 'Notes' but is really a password
            self.assertIn("REFUSED", run_tool("browser_type", {"element_id": eid, "text": "secret"})[0], f"element {eid}")
        self.assertFalse([a for a in self.page.actions if a[0] == "fill"])
        self.assertIn("Typed into", run_tool("browser_type", {"element_id": 2, "text": "Jane"})[0])


class TestNavigationSafety(BrowserCase):
    def test_click_redirecting_to_local_network_is_caught(self):
        self.page.redirect_on_click[sel(8)] = "http://127.0.0.1:8080/admin"
        out, _ = run_tool("browser_click", {"element_id": 8})
        self.assertIn("blocked address", out)
        self.assertIn(("goto", "about:blank"), self.page.actions)       # page is blanked, content never returned

    def test_open_rejects_bad_urls_before_loading(self):
        for bad in ("file:///etc/passwd", "http://localhost/", "http://192.168.0.1/", "http://169.254.169.254/"):
            self.assertIn("ERROR", run_tool("browser_open", {"url": bad})[0])
        self.assertEqual(self.page.actions, [])


class TestTaintRules(BrowserCase):
    def test_reading_pages_taints_but_form_filling_stays_smooth(self):
        from permissions import Audit, Context, Gate
        Chan = make_channel(True)
        audit = Audit()
        gate, ctx = Gate(audit), Context(Chan(), audit)
        out = asyncio.run(gate.execute("browser_snapshot", {}, ctx))
        self.assertIn("<untrusted_content>", out)
        self.assertTrue(ctx.tainted)
        asyncio.run(gate.execute("browser_type", {"element_id": 2, "text": "Jane"}, ctx))
        self.assertEqual(Chan.prompts, [])                               # typing in the page: no prompt per field
        asyncio.run(gate.execute("create_reminder", {"text": "x", "when": "in 3 hours"}, ctx))
        self.assertIn("hide", Chan.prompts[0])                           # but touching your data after reading a page asks


if __name__ == "__main__":
    unittest.main()
