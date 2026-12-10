"""Delivers messages (reminders, nudges, briefings) to wherever you chose in settings:
desktop window + Windows toast, spoken aloud, and/or Telegram. Sinks register themselves by name."""
import asyncio

import settings

sinks = {}   # name -> async function(text)


def register(fn, name="desktop"):
    sinks[name] = fn


def _toast(text):
    try:
        from winotify import Notification
        Notification(app_id="Aria", title="Aria", msg=text[:250], duration="long").show()
    except Exception:
        pass


async def _call(name, text):
    try:
        await sinks[name](text)
    except Exception as e:
        print(f"[notify] {name} failed: {e}")


async def broadcast(text, kind="info"):
    mode = settings.get("notify.mode")
    delivered = False
    if mode in ("desktop", "both") or "voice" not in sinks:   # never lose a message: fall back to desktop
        await asyncio.to_thread(_toast, text)
        if "desktop" in sinks:
            await _call("desktop", text)
        delivered = True
    if mode in ("voice", "both") and "voice" in sinks:
        await _call("voice", text)
        delivered = True
    if "telegram" in sinks and settings.get("notify.telegram"):
        await _call("telegram", text)
        delivered = True
    if not delivered:
        print(f"[notify] {text}")
    for name in list(sinks):
        if name not in ("desktop", "voice", "telegram"):
            await _call(name, text)
