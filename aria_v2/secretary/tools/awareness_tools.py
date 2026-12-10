import settings
from registry import tool, AUTO


@tool("awareness", AUTO, private=True,
      desc="Which app and window is the user in right now? Only works if the user enabled desktop awareness. Never recorded or logged.")
def what_am_i_doing():
    if not settings.get("awareness.enabled"):
        return "Desktop awareness is off. The user can enable it with: change_setting awareness.enabled on."
    from tools.apps import _foreground_info
    proc, title = _foreground_info()
    if not proc and not title:
        return "Couldn't tell which window is active."
    return f"Active app: {proc or 'unknown'}; window title: {title or '(none)'}"
