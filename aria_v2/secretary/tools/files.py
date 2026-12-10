"""File tools, sandboxed to config.ALLOWED_DIRS (Documents/Desktop/Downloads/workspace by default).

Extra protections: nothing can be written/moved/deleted inside a .git folder (git hooks would be code
execution), `.env`/key files can't be written, and files Windows runs on double-click (.bat, .ps1, .exe,
.lnk ...) can't be created. Reading a file counts as reading untrusted content (a downloaded file can hide
instructions), so later actions that touch your data ask for approval."""
import shutil
from pathlib import Path

import config as cfg
from registry import tool, AUTO, LOGGED, CONFIRM
from util import clip

BLOCKED_WRITE_EXT = {".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".hta", ".exe",
                     ".dll", ".lnk", ".scr", ".msi", ".reg", ".com", ".pif", ".cpl", ".jar"}
BLOCKED_WRITE_NAMES = {".env", "id_rsa", "id_ed25519", "authorized_keys", "known_hosts"}


def _safe(p, write=False):
    path = Path(p).expanduser()
    if not path.is_absolute():
        path = cfg.WORKSPACE / path
    path = path.resolve()
    if not any(path == d or d in path.parents for d in cfg.ALLOWED_DIRS):
        allowed = ", ".join(str(d) for d in cfg.ALLOWED_DIRS)
        raise PermissionError(f"'{path}' is outside the allowed folders ({allowed}).")
    if write:
        if ".git" in path.parts:
            raise PermissionError("Changing anything inside a .git folder is not allowed.")
        if path.name.lower() in BLOCKED_WRITE_NAMES or path.name.lower().startswith(".env"):
            raise PermissionError(f"Writing '{path.name}' (credentials/keys) is not allowed.")
        if path.suffix.lower() in BLOCKED_WRITE_EXT:
            raise PermissionError(f"Creating '{path.suffix}' files is not allowed (Windows could run them).")
    return path


@tool("files", AUTO, untrusted=True, desc="List files in a folder (default: the assistant's own workspace folder).",
      params={"folder": "Folder path; blank = workspace"})
def list_files(folder: str = ""):
    p = _safe(folder or cfg.WORKSPACE)
    if not p.exists():
        return f"'{p}' does not exist."
    items = sorted(p.iterdir(), key=lambda x: (x.is_file(), x.name.lower()))
    return "\n".join(f"{'[dir] ' if x.is_dir() else ''}{x.name}" for x in items[:300]) or "(empty)"


@tool("files", AUTO, untrusted=True, desc="Read a file's text (txt, md, csv, code, and PDF text).", params={"path": "File path"})
def read_file(path: str):
    p = _safe(path)
    if not p.exists():
        return f"'{p}' does not exist."
    if p.suffix.lower() == ".pdf":
        try:
            from pypdf import PdfReader
            r = PdfReader(str(p))
            return clip("\n".join((pg.extract_text() or "") for pg in r.pages[:30]), 6000) or "(no extractable text)"
        except ImportError:
            return "ERROR: reading PDFs needs the 'pypdf' package (pip install pypdf)."
        except Exception as e:
            return f"ERROR reading PDF: {e}"
    if p.stat().st_size > 5_000_000:
        return "ERROR: file is larger than 5MB."
    return clip(p.read_text(encoding="utf-8", errors="replace"), 6000)


@tool("files", LOGGED, desc="Create a new text file inside the allowed folders. Overwriting an existing file asks for confirmation.",
      params={"path": "File path", "content": "Text content"})
async def write_file(path: str, content: str, ctx=None):
    p = _safe(path, write=True)
    if p.exists():
        if not await ctx.confirm(f"Overwrite existing file?\n{p}"):
            return "USER DECLINED overwriting the existing file."
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return f"Wrote {len(content)} chars to {p}."


@tool("files", CONFIRM, desc="Move or rename a file.", params={"src": "Source path", "dst": "Destination path"},
      describe=lambda a: f"Move file:\n{a.get('src')}\n\u2192 {a.get('dst')}")
def move_file(src: str, dst: str):
    s, d = _safe(src, write=True), _safe(dst, write=True)
    d.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(s), str(d))
    return f"Moved to {d}."


@tool("files", CONFIRM, desc="Send a file to the Recycle Bin (recoverable, not permanent delete).",
      params={"path": "File path"}, describe=lambda a: f"Delete (to Recycle Bin): {a.get('path')}")
def delete_file(path: str):
    p = _safe(path, write=True)
    from send2trash import send2trash
    send2trash(str(p))
    return f"Moved {p.name} to the Recycle Bin."
