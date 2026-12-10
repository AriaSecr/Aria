"""Developer help: search a project, and use git with a strict allowlist.
There is deliberately NO general 'run a command' tool. git runs without a shell, only the sub-commands and
options listed below are accepted, repo-configured helper programs are disabled (a hostile repo can't make
git run its own programs), and nothing can be written inside .git."""
import os
import re
import shlex
import shutil
import subprocess
from fnmatch import fnmatch
from pathlib import Path

import config as cfg
from registry import tool, AUTO, CONFIRM
from tools.files import _safe
from util import clip

SKIP_DIRS = {".git", "venv", ".venv", "node_modules", "__pycache__", ".mypy_cache", ".pytest_cache", "dist", "build"}
REV = re.compile(r"^[A-Za-z0-9._/~^@{}:-]{1,100}$")
READ_FLAGS = {
    "status": {"-s", "--short", "-b", "--branch", "--porcelain"},
    "diff": {"--stat", "--cached", "--staged", "--name-only", "--name-status", "--shortstat"},
    "log": {"--oneline", "--graph", "--decorate", "--stat", "--name-only"},
    "show": {"--stat", "--name-only", "--oneline"},
    "branch": {"-a", "-v", "-vv", "--list", "-r"},
}
NO_HELPERS = ["--no-pager", "-c", "core.fsmonitor=false", "-c", "core.pager=cat", "-c", "diff.external=",
              "-c", "core.sshCommand=", "-c", "protocol.ext.allow=never"]


@tool("dev", AUTO, untrusted=True, desc="Search for text inside the files of a project folder (case-insensitive, plain text).",
      params={"text": "Text to find", "folder": "Project folder (blank = workspace)", "file_glob": "e.g. *.py (default all)"})
def search_project(text: str, folder: str = "", file_glob: str = "*"):
    if not text.strip():
        return "ERROR: nothing to search for."
    root, needle, hits, scanned = _safe(folder or cfg.WORKSPACE), text.lower(), [], 0
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for fn in files:
            fp = Path(dirpath) / fn
            if not fnmatch(fn, file_glob):
                continue
            try:
                _safe(str(fp))                      # skips symlinks that point outside the allowed folders
                if fp.stat().st_size > 1_000_000:
                    continue
                lines = fp.read_text(encoding="utf-8").splitlines()
            except (PermissionError, UnicodeDecodeError, OSError):
                continue
            scanned += 1
            for i, line in enumerate(lines, 1):
                if needle in line.lower():
                    hits.append(f"{fp.relative_to(root)}:{i}: {line.strip()[:160]}")
                    if len(hits) >= 50:
                        return "\n".join(hits) + "\n(first 50 matches)"
            if scanned > 3000:
                return "\n".join(hits) + "\n(stopped after 3000 files)"
    return "\n".join(hits) or f"No matches in {scanned} files."


def _env():
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_PAGER="cat")
    for k in ("GIT_EXTERNAL_DIFF", "GIT_SSH_COMMAND", "GIT_ASKPASS", "GIT_PROXY_COMMAND"):
        env.pop(k, None)
    return env


def _run_git(root, args):
    git = shutil.which("git")
    if not git:
        return "ERROR: git is not installed (or not on PATH)."
    try:
        r = subprocess.run([git, *NO_HELPERS, "-C", str(root), *args], capture_output=True, text=True,
                           timeout=30, env=_env(), stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return "ERROR: git took too long."
    out = (r.stdout or "") + (("\n" + r.stderr) if r.returncode and r.stderr else "")
    return clip(out.strip() or "(no output)", cfg.MAX_TOOL_CHARS)


def _clean_path(root, p):
    if p.startswith("-") or os.path.isabs(p) or ".." in Path(p).parts:
        raise ValueError(f"path '{p}' is not allowed (must be inside the project, no '..').")
    return p


def parse_read(command, root):
    toks = shlex.split(command)
    if not toks or toks[0] not in READ_FLAGS:
        raise ValueError(f"Only these read-only git commands are allowed: {', '.join(READ_FLAGS)}.")
    sub, args, i, after_dd = toks[0], [], 1, False
    while i < len(toks):
        t = toks[i]
        if t == "--":
            after_dd = True
            args.append(t)
        elif after_dd:
            args.append(_clean_path(root, t))
        elif t.startswith("-"):
            if t in READ_FLAGS[sub]:
                args.append(t)
            elif sub == "log" and (re.fullmatch(r"-\d{1,3}", t) or re.fullmatch(r"--max-count=\d{1,3}", t)):
                args.append(t)
            elif sub == "log" and t == "-n" and i + 1 < len(toks) and re.fullmatch(r"\d{1,3}", toks[i + 1]):
                args += [t, toks[i + 1]]
                i += 1
            else:
                raise ValueError(f"option '{t}' is not allowed for git {sub}.")
        elif sub in ("status", "branch"):
            raise ValueError(f"git {sub} takes no extra arguments here.")
        elif t.startswith("/") or re.match(r"^[A-Za-z]:[\\/]", t):
            raise ValueError(f"absolute path '{t}' is not allowed (stay inside the project).")
        elif REV.match(t):
            args.append(t)        # a revision (HEAD~1, main..dev) or a relative path
            if ".." in Path(t).parts:
                raise ValueError(f"'{t}' is not allowed.")
        else:
            raise ValueError(f"argument '{t}' is not allowed.")
        i += 1
    extra = ["--no-ext-diff", "--no-textconv"] if sub in ("diff", "log", "show") else []
    return [sub, *extra, *args]


@tool("dev", AUTO, untrusted=True,
      desc="Run a READ-ONLY git command in a project folder. Allowed: status, diff, log, show, branch (with safe options).",
      params={"command": "e.g. 'status -s', 'diff --stat', 'log --oneline -n 10', 'show HEAD --stat'", "folder": "Project folder"})
def git_read(command: str, folder: str = ""):
    root = _safe(folder or cfg.WORKSPACE)
    try:
        args = parse_read(command, root)
    except ValueError as e:
        return f"REFUSED: {e}"
    return _run_git(root, args)


def parse_save(command, root):
    toks = shlex.split(command)
    if toks[:1] == ["add"] and len(toks) > 1:
        return ["add", "--", *[_clean_path(root, p) for p in toks[1:]]]
    if len(toks) == 3 and toks[0] == "commit" and toks[1] == "-m":
        msg = toks[2].strip()
        if not msg or len(msg) > 200 or "\n" in msg or "\r" in msg:
            raise ValueError("commit message must be 1-200 characters on one line.")
        return ["commit", "-m", msg]
    raise ValueError("Only 'add <paths>' and 'commit -m \"message\"' are allowed (no push, reset, checkout, amend...).")


def _describe_save(a):
    return f"git {a.get('command')}\nin folder: {a.get('folder') or '(workspace)'}"


@tool("dev", CONFIRM, describe=_describe_save,
      desc="Stage files or make a commit in a project (git add <paths> / git commit -m \"message\"). Always asks the user.",
      params={"command": "'add file1 file2' or 'commit -m \"message\"'", "folder": "Project folder"})
def git_save(command: str, folder: str = ""):
    root = _safe(folder or cfg.WORKSPACE)
    try:
        args = parse_save(command, root)
    except ValueError as e:
        return f"REFUSED: {e}"
    return _run_git(root, args)
