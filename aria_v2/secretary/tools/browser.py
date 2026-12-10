"""Browser control with Playwright (your Edge/Chrome, a separate Aria profile).

How elements are identified: the snapshot TAGS every visible clickable/fillable element in the page itself
(data-aria-id="N") and lists them. Click/type then find exactly that tag, so the number you were shown always
means the same element. (An earlier version indexed two different lists, which could hit the wrong element.)

Safety:
- Opening/reading pages is automatic. Page text is untrusted data (prompt-injection defence).
- Typing into normal fields is automatic, but password/card/security-code fields are refused in code, checked
  against the LIVE element, and must be filled by you (browser_handoff).
- Clicking or pressing Enter asks you first when it could submit something: submit buttons, anything with
  words like book/pay/send/confirm/delete, or Enter inside a multi-field form. The prompt shows the page and
  the exact form contents. Plain links and buttons just work.
- After every click/navigation the final address is re-checked; localhost, LAN and file:// are blocked.
"""
import asyncio
import re
import time

import config as cfg
from registry import tool, AUTO, LOGGED, CONFIRM
from util import clip, url_ok

_pw = _ctx = _page = None
_elements = {}
_last_use = 0.0
_lock = asyncio.Lock()

RISKY = re.compile(r"\b(submit|book|booking|reserve|reservation|confirm|pay|payment|purchase|buy|order|checkout|"
                   r"place|send|delete|remove|subscribe|sign ?up|register|donate|apply|complete|cancel)\b", re.I)
ALLOWED_KEYS = {"Enter", "Tab", "Escape", "ArrowDown", "ArrowUp", "PageDown", "PageUp", "Space"}
_SENSITIVE_KEYWORDS = (
    "password", "passwd", "pwd", "card number", "cardnumber", "credit card", "debit card", "cvv", "cvc", "cvv2",
    "cvc2", "security code", "card verification", "card security", "expir", "cc-number", "cc-exp", "cc-csc",
    "ssn", "social security", "routing number", "account number", "iban", "pin code", "otp", "one-time code",
    "one time passcode", "2fa", "two-factor", "two factor", "verification code", "auth code")

SNAP_JS = r"""() => {
  document.querySelectorAll('[data-aria-id]').forEach(e => e.removeAttribute('data-aria-id'));
  const sel = 'a[href],button,input:not([type=hidden]),textarea,select,[role=button],[role=link],[role=checkbox],[role=tab],summary,[onclick]';
  const out = []; let n = 0;
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect(), st = getComputedStyle(el);
    if (r.width < 2 || r.height < 2 || st.visibility === 'hidden' || st.display === 'none' || el.disabled) continue;
    n++; el.setAttribute('data-aria-id', String(n));
    const tag = el.tagName.toLowerCase(), type = (el.getAttribute('type') || '').toLowerCase();
    let label = el.getAttribute('aria-label') || (el.labels && el.labels[0] && el.labels[0].innerText) ||
                el.placeholder || el.innerText || el.value || el.title || el.name || '';
    label = label.replace(/\s+/g, ' ').trim().slice(0, 80);
    let extra = '';
    if (tag === 'input' || tag === 'textarea') extra = type === 'password' ? ' value=<hidden>' : (el.value ? ' value="' + el.value.slice(0, 40) + '"' : '');
    if (tag === 'select') extra = ' options=[' + [...el.options].slice(0, 12).map(o => o.text.trim()).join(' | ') + ']';
    if (type === 'checkbox' || type === 'radio') extra = el.checked ? ' [checked]' : ' [unchecked]';
    if (tag === 'a') extra = ' -> ' + (el.getAttribute('href') || '').slice(0, 70);
    out.push({id: n, tag, type, label, name: el.name || '', elid: el.id || '', extra});
    if (n >= 150) break;
  }
  return {url: location.href, title: document.title, elements: out};
}"""

LIVE_JS = r"""el => ({tag: el.tagName.toLowerCase(), type: (el.getAttribute('type') || '').toLowerCase(),
  label: (el.getAttribute('aria-label') || el.placeholder || '') + ' ' + (el.getAttribute('autocomplete') || ''),
  name: el.name || '', elid: el.id || ''})"""

FORM_JS = r"""el => {
  if (!el) return null;
  const f = el.form || el.closest('form'); const vals = []; let n = 0; let submitText = '';
  if (f) for (const i of f.elements) {
    const t = (i.type || '').toLowerCase();
    if (t === 'submit' || t === 'image') { if (!submitText) submitText = (i.innerText || i.value || '').trim(); continue; }
    if (t === 'button' || t === 'reset' || t === 'hidden' || !(i.name || i.id)) continue;
    n++;
    const v = t === 'password' ? '<hidden>' : (t === 'checkbox' || t === 'radio' ? (i.checked ? 'checked' : 'unchecked') : (i.value || ''));
    vals.push((i.name || i.id) + ' = ' + String(v).slice(0, 80));
  }
  return {tag: el.tagName.toLowerCase(), type: (el.getAttribute('type') || '').toLowerCase(),
          text: ((el.innerText || el.value || el.getAttribute('aria-label') || '') + '').trim().slice(0, 80),
          inForm: !!f, values: vals.slice(0, 25), nFields: n, submitText: submitText.slice(0, 80), url: location.href};
}"""


def is_sensitive_field(el):
    if (el.get("type") or "").lower() == "password":
        return True
    blob = " ".join(str(el.get(k, "")) for k in ("label", "name", "elid", "id")).lower()
    return any(k in blob for k in _SENSITIVE_KEYWORDS)


def risky_click(info):
    submit = info["type"] == "submit" or (info["tag"] == "button" and info["inForm"] and info["type"] != "button")
    return submit or bool(RISKY.search(info["text"] or ""))


def risky_enter(info):
    return bool(info and info["inForm"] and (info["nFields"] >= 2 or RISKY.search(info["submitText"] or "")))


def describe(info, action):
    lines = [action, f"Page: {info['url']}"]
    if info["values"]:
        lines += ["Form contents:"] + [f"  {v}" for v in info["values"]]
    return "\n".join(lines)


async def _ensure():
    global _pw, _ctx, _page, _last_use
    async with _lock:
        if _page and not _page.is_closed():
            _last_use = time.time()
            return _page
        from playwright.async_api import async_playwright
        _pw = await async_playwright().start()
        kw = dict(user_data_dir=str(cfg.DATA / "browser_profile"), headless=cfg.BROWSER_HEADLESS,
                  viewport={"width": 1280, "height": 900})
        try:
            _ctx = await _pw.chromium.launch_persistent_context(channel=cfg.BROWSER_CHANNEL or None, **kw)
        except Exception:
            _ctx = await _pw.chromium.launch_persistent_context(**kw)
        _ctx.on("page", _on_new_page)
        _page = _ctx.pages[0] if _ctx.pages else await _ctx.new_page()
        _last_use = time.time()
        asyncio.create_task(_idle_watch())
        return _page


def _on_new_page(p):
    global _page
    _page = p      # follow links that open in a new tab


async def _idle_watch():
    while _page and not _page.is_closed():
        await asyncio.sleep(20)
        if time.time() - _last_use > cfg.BROWSER_IDLE_SEC:
            await close()
            return


async def close():
    """Free the ~500MB-1GB Chromium uses once a browsing task is done."""
    global _ctx, _page, _pw
    try:
        if _ctx:
            await _ctx.close()
        if _pw:
            await _pw.stop()
    except Exception:
        pass
    _ctx = _page = _pw = None


async def _check_url():
    """Re-check where we actually ended up (redirects, clicks). Returns the reason if blocked."""
    ok, why = await asyncio.to_thread(url_ok, _page.url)
    if ok:
        return None
    try:
        await _page.goto("about:blank")
    except Exception:
        pass
    return why


async def _snapshot():
    global _elements
    page = await _ensure()
    try:
        await page.wait_for_load_state("domcontentloaded", timeout=8000)
    except Exception:
        pass
    await asyncio.sleep(0.6)
    data, err = None, None
    for _ in range(2):
        try:
            data = await page.evaluate(SNAP_JS)
            break
        except Exception as e:
            err = e
            await asyncio.sleep(1)
    if data is None:
        return f"ERROR reading page: {err}"
    _elements = {e["id"]: e for e in data["elements"]}
    lines = [f"URL: {data['url']}", f"Title: {data['title']}", "", "INTERACTIVE ELEMENTS (use the number as element_id):"]
    for e in data["elements"]:
        kind = f"{e['tag']}({e['type']})" if e["type"] else e["tag"]
        lines.append(f"[{e['id']}] {kind} \"{e['label'] or '(no label)'}\"{e['extra']}")
    return "\n".join(lines)


def _locator(element_id):
    return _page.locator(f'[data-aria-id="{int(element_id)}"]')


async def _find(element_id):
    if element_id not in _elements:
        return None, "ERROR: unknown element id; call browser_snapshot for fresh ids."
    loc = _locator(element_id)
    if await loc.count() == 0:
        return None, "ERROR: that element is gone (the page changed); call browser_snapshot for fresh ids."
    return loc.first, None


@tool("browser", AUTO, desc="Open a URL in the visible browser and list its numbered clickable/fillable elements.",
      params={"url": "Full http(s) URL"}, untrusted=True)
async def browser_open(url: str):
    ok, why = await asyncio.to_thread(url_ok, url)
    if not ok:
        return f"ERROR: {why}"
    page = await _ensure()
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
    except Exception as e:
        return f"ERROR: could not load the page: {e}"
    await asyncio.sleep(1)
    blocked = await _check_url()
    if blocked:
        return f"ERROR: navigation ended up at a blocked address ({blocked})."
    return clip(await _snapshot(), cfg.MAX_TOOL_CHARS)


@tool("browser", AUTO, desc="Re-scan the current page's elements (do this after any click or navigation before using ids).",
      untrusted=True)
async def browser_snapshot():
    if not _page:
        return "ERROR: no page is open. Use browser_open first."
    return clip(await _snapshot(), cfg.MAX_TOOL_CHARS)


@tool("browser", AUTO, desc="Read the visible text of the current page (results, confirmations, menus).", untrusted=True)
async def browser_read():
    if not _page:
        return "ERROR: no page is open."
    text = await _page.evaluate("() => document.body.innerText")
    return clip(" ".join(text.split()), cfg.MAX_TOOL_CHARS)


@tool("browser", LOGGED, sandboxed=True, untrusted=True,
      desc="Click an element by id from the latest snapshot. Asks the user first when the click could submit, book, pay, send or delete.",
      params={"element_id": "Id from browser_open/browser_snapshot"})
async def browser_click(element_id: int, ctx=None):
    loc, err = await _find(element_id)
    if err:
        return err
    info = await loc.evaluate(FORM_JS)
    label = _elements[element_id]["label"] or info["text"]
    if risky_click(info):
        if not await ctx.confirm(describe(info, f"CLICK \u201c{label}\u201d")):
            return "USER DECLINED this click. Do not retry it."
    try:
        await loc.click(timeout=8000)
    except Exception as e:
        return f"ERROR clicking '{label}': {e}"
    await asyncio.sleep(1)
    blocked = await _check_url()
    if blocked:
        return f"ERROR: that click led to a blocked address ({blocked})."
    return f"Clicked '{label}'. New page state:\n{clip(await _snapshot(), cfg.MAX_TOOL_CHARS)}"


@tool("browser", LOGGED, sandboxed=True,
      desc="Type text into a field by id. Password, card, security-code and one-time-code fields are refused; use browser_handoff for those.",
      params={"element_id": "Id from a snapshot", "text": "Text to type"})
async def browser_type(element_id: int, text: str):
    loc, err = await _find(element_id)
    if err:
        return err
    live = await loc.evaluate(LIVE_JS)                      # check the real element, not just the snapshot
    if is_sensitive_field(_elements[element_id]) or is_sensitive_field(live):
        return ("REFUSED: this looks like a password, payment or security-code field. The user must enter it "
                "themselves \u2014 use browser_handoff.")
    try:
        await loc.fill(text, timeout=8000)
    except Exception as e:
        return f"ERROR typing into the field: {e}"
    return f"Typed into '{_elements[element_id]['label']}'."


@tool("browser", LOGGED, sandboxed=True, desc="Choose an option in a dropdown by its visible text.",
      params={"element_id": "Id of the dropdown", "option": "Visible option text"})
async def browser_select(element_id: int, option: str):
    loc, err = await _find(element_id)
    if err:
        return err
    try:
        await loc.select_option(label=option, timeout=8000)
    except Exception:
        try:
            await loc.select_option(value=option, timeout=8000)
        except Exception as e:
            return f"ERROR selecting '{option}': {e}"
    return f"Selected '{option}'."


@tool("browser", LOGGED, sandboxed=True, untrusted=True,
      desc="Press a key (Enter, Tab, Escape, ArrowDown, ArrowUp, PageDown, PageUp, Space). Enter inside a multi-field form asks the user first.",
      params={"key": "One of the allowed key names"})
async def browser_press(key: str, ctx=None):
    if key not in ALLOWED_KEYS:
        return f"ERROR: key must be one of {', '.join(sorted(ALLOWED_KEYS))}."
    page = await _ensure()
    if key == "Enter":
        handle = await page.evaluate_handle("document.activeElement")
        info = await page.evaluate(FORM_JS, handle)
        if risky_enter(info) and not await ctx.confirm(describe(info, "PRESS ENTER (submits this form)")):
            return "USER DECLINED. Do not retry."
    await page.keyboard.press(key)
    await asyncio.sleep(1)
    blocked = await _check_url()
    if blocked:
        return f"ERROR: that led to a blocked address ({blocked})."
    return clip(await _snapshot(), cfg.MAX_TOOL_CHARS)


@tool("browser", CONFIRM, sandboxed=True,
      desc="Hand control to the human for a step you must not do: logins, CAPTCHAs, 2FA, entering payment details.",
      params={"reason": "Why (e.g. 'enter card details', 'CAPTCHA', 'login')"},
      describe=lambda a: f"Please take over the browser window: {a.get('reason')}\nApprove when you're done (Decline to cancel).")
async def browser_handoff(reason: str):
    if _page:
        try:
            await _page.bring_to_front()
        except Exception:
            pass
    return "The user did that step themselves. Take a fresh browser_snapshot before continuing."


@tool("browser", LOGGED, desc="Close the browser to free memory when browsing is finished.")
async def browser_close():
    await close()
    return "Browser closed."
