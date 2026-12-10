"""Open/control desktop applications.

SECURITY MODEL
- open_app can launch ONLY the applications in ALLOWLIST below. The user-supplied `name` is used
  purely as a dict key lookup -- it is never concatenated into a command line, passed to a shell,
  or used to build a subprocess argv. An unrecognized name is rejected outright. There is no way
  to reach cmd.exe, PowerShell, WSL, a script host, or an arbitrary .exe/.bat/.lnk path through
  this tool, so it cannot be chained into arbitrary command execution.
- type_text and press_keys send input to whatever window currently has focus. Because that is a
  generically powerful capability, both: (a) require CONFIRM, (b) are hard-refused in code, not
  just by prompt instruction, when the focused window looks like a shell/terminal/Run dialog, and
  (c) refuse specific key combinations (Win+R, Win+X) that themselves open a shell.
"""
import asyncio
import ctypes
import os

from registry import tool, LOGGED, CONFIRM

# --- open_app: fixed allowlist, no shell involved ------------------------------------------------
# Each entry is EITHER a Windows shell "verb" URI (handled by the OS, takes no arguments, cannot
# spawn a shell) OR a bare well-known executable name resolved by Windows' own App Paths /
# System32 lookup via ShellExecute (os.startfile). Nothing here is built from user input.
ALLOWLIST = {
    "notepad":    {"exe": "notepad.exe"},
    "paint":      {"exe": "mspaint.exe"},
    "explorer":   {"exe": "explorer.exe"},
    "edge":       {"exe": "msedge.exe"},
    "chrome":     {"exe": "chrome.exe"},
    "word":       {"exe": "WINWORD.EXE"},
    "excel":      {"exe": "EXCEL.EXE"},
    "powerpoint": {"exe": "POWERPNT.EXE"},
    "spotify":    {"exe": "Spotify.exe"},
    "settings":   {"uri": "ms-settings:"},
    "calculator": {"uri": "calculator:"},
    "camera":     {"uri": "microsoft.windows.camera:"},
    "mail":       {"uri": "outlookmail:"},
    "calendar":   {"uri": "outlookcal:"},
}
_ALLOWED_NAMES = ", ".join(sorted(ALLOWLIST))


@tool("apps", LOGGED,
      desc=f"Open one of a fixed set of safe applications: {_ALLOWED_NAMES}. No other application, "
           "path, file, URL, or command can be launched through this tool.",
      params={"name": f"One of: {_ALLOWED_NAMES}"})
async def open_app(name: str):
    entry = ALLOWLIST.get((name or "").strip().lower())
    if not entry:
        return f"ERROR: '{name}' is not an allowed application. Allowed: {_ALLOWED_NAMES}."
    target = entry.get("uri") or entry["exe"]
    try:
        # os.startfile uses ShellExecute on a single fixed string from our own dict; it never
        # invokes cmd.exe and never sees the caller's original `name` argument.
        await asyncio.to_thread(os.startfile, target)  # noqa: S606 (Windows-only, by design)
        return f"Opened {name}."
    except AttributeError:
        return "ERROR: this tool only works on Windows."
    except Exception as e:
        return f"ERROR opening {name}: {e}"


@tool("apps", CONFIRM, desc="Close an application by its window title (best match).",
      params={"title_contains": "Text that appears in the window title"},
      describe=lambda a: f"Close the window matching: {a.get('title_contains')}")
async def close_app(title_contains: str):
    def _close():
        from pywinauto import Desktop
        wins = [w for w in Desktop(backend="uia").windows() if title_contains.lower() in (w.window_text() or "").lower()]
        if not wins:
            return f"No open window matches '{title_contains}'."
        wins[0].close()
        return f"Closed '{wins[0].window_text()}'."
    return await asyncio.to_thread(_close)


# --- shared guard: don't let keystrokes land in a shell/terminal ---------------------------------
_SHELL_PROCESS_NAMES = {
    "cmd.exe", "powershell.exe", "pwsh.exe", "wsl.exe", "bash.exe", "sh.exe",
    "windowsterminal.exe", "conhost.exe", "wt.exe", "mshta.exe", "wscript.exe",
    "cscript.exe", "python.exe", "pythonw.exe",
}
_SHELL_TITLE_HINTS = ("command prompt", "powershell", "windows terminal", "wsl")


def _foreground_info():
    """Best-effort (process_name, window_title) for whatever window is focused right now.
    Returns ("", "") if this can't be determined (e.g. not running on Windows) -- callers must
    not treat that as a pass; it only disables this *extra* check, the allowlist above is the
    primary defense and always applies."""
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return "", ""
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        name = ""
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if h:
            buf = ctypes.create_unicode_buffer(260)
            size = ctypes.c_ulong(260)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                name = buf.value.rsplit("\\", 1)[-1].lower()
            kernel32.CloseHandle(h)
        length = user32.GetWindowTextLengthW(hwnd)
        title_buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title_buf, length + 1)
        return name, title_buf.value.lower()
    except Exception:
        return "", ""


def _target_is_shell():
    name, title = _foreground_info()
    if name in _SHELL_PROCESS_NAMES:
        return True
    return title.strip() == "run" or any(hint in title for hint in _SHELL_TITLE_HINTS)


def _normalize_combo(keys):
    return "+".join(sorted(p.strip().lower().replace("windows", "win") for p in keys.split("+")))


_BLOCKED_COMBOS = {_normalize_combo(k) for k in ("win+r", "win+x")}


@tool("apps", CONFIRM,
      desc="Type text into whichever window currently has focus (e.g. after opening Notepad). "
           "Refused if the focused window looks like a command shell or terminal.",
      params={"text": "Text to type"},
      describe=lambda a: f"Type into the focused window:\n\u201c{a.get('text')}\u201d")
async def type_text(text: str):
    if _target_is_shell():
        return ("REFUSED: the focused window looks like a command shell/terminal. Typing there is "
                "blocked for security. If you need to run something there, please type it yourself.")

    def _type():
        import keyboard
        keyboard.write(text, delay=0.01)
    await asyncio.to_thread(_type)
    return "Typed."


@tool("apps", CONFIRM,
      desc="Send a keyboard shortcut to the focused window, e.g. 'ctrl+s', 'alt+f4', 'enter'. "
           "Shortcuts that open a shell (Win+R, Win+X) are always refused.",
      params={"keys": "Key combo in 'keyboard' library syntax"},
      describe=lambda a: f"Send keys '{a.get('keys')}' to the focused window")
async def press_keys(keys: str):
    if _normalize_combo(keys) in _BLOCKED_COMBOS:
        return f"REFUSED: '{keys}' opens the Run dialog or a system menu that can launch a shell; this is blocked."
    if _target_is_shell():
        return ("REFUSED: the focused window looks like a command shell/terminal. Sending keystrokes "
                "there is blocked for security.")

    def _press():
        import keyboard
        keyboard.send(keys)
    await asyncio.to_thread(_press)
    return f"Sent {keys}."
