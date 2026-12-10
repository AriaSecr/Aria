"""Central configuration. Everything is overridable from .env."""
import os
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # optional
    load_dotenv = None

ROOT = Path(__file__).resolve().parent
if load_dotenv:
    load_dotenv(ROOT / ".env")


def _get(name, default=""):
    return os.getenv(name, default).strip()


def _bool(name, default=False):
    return _get(name, str(default)).lower() in ("1", "true", "yes", "on")


def _num(name, default, cast=int):
    try:
        return cast(_get(name, str(default)))
    except ValueError:
        return default


DATA = Path(_get("SECRETARY_HOME") or Path.home() / ".secretary").expanduser()
WORKSPACE = DATA / "workspace"
for _p in (DATA, WORKSPACE):
    _p.mkdir(parents=True, exist_ok=True)

PROFILE_PATH = DATA / "profile.md"
if not PROFILE_PATH.exists():
    PROFILE_PATH.write_text(
        "# About me\n- Name:\n- City / timezone:\n- Phone (for reservations):\n- Email:\n"
        "- Dietary restrictions / allergies:\n- Usual party size for dinner:\n\n"
        "# Preferences\n- Keep replies short.\n\n# Routines\n", encoding="utf-8")
PROFILE_MAX_CHARS = _num("PROFILE_MAX_CHARS", 2500)

# --- brain ---
ASSISTANT_NAME = _get("ASSISTANT_NAME", "Aria")
LLM_BASE_URL = _get("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
LLM_API_KEY = _get("LLM_API_KEY")
LLM_MODEL = _get("LLM_MODEL", "gemini-2.5-flash")
FALLBACK_BASE_URL = _get("FALLBACK_BASE_URL")
FALLBACK_MODEL = _get("FALLBACK_MODEL", "qwen2.5:3b")
MAX_STEPS = _num("MAX_STEPS", 10)
HISTORY_TURNS = _num("HISTORY_TURNS", 6)
MAX_TOOL_CHARS = _num("MAX_TOOL_CHARS", 6000)
ROUTE_TOOLS = _bool("ROUTE_TOOLS", True)   # expose only relevant tool groups (helps small models)

# --- safety ---
CONFIRM_TIMEOUT = _num("CONFIRM_TIMEOUT", 300)

# --- files ---
_home = Path.home()
_cands = [_home]
for _v in ("OneDrive", "OneDriveConsumer"):
    if os.getenv(_v):
        _cands.append(Path(os.environ[_v]))
_default_dirs = [c / n for n in ("Documents", "Desktop", "Downloads") for c in _cands if (c / n).exists()]
_user_dirs = [Path(p).expanduser() for p in _get("ALLOWED_DIRS").split(";") if p.strip()]
ALLOWED_DIRS = []
for _d in (_user_dirs or _default_dirs) + [WORKSPACE]:
    _d = _d.resolve()
    if _d not in ALLOWED_DIRS:
        ALLOWED_DIRS.append(_d)

# --- channels ---
ENABLE_DESKTOP = _bool("ENABLE_DESKTOP", True)
ENABLE_TELEGRAM = _bool("ENABLE_TELEGRAM", True)
ENABLE_VOICE = _bool("ENABLE_VOICE", True)   # only starts the idle voice thread; the mic stays off until voice.enabled
TELEGRAM_TOKEN = _get("TELEGRAM_TOKEN")
TELEGRAM_OWNER_ID = _num("TELEGRAM_OWNER_ID", 0)
HOTKEY = _get("HOTKEY", "ctrl+alt+space")
VOICE_HOTKEY = _get("VOICE_HOTKEY", "ctrl+alt+v")

# --- voice ---
WAKE_WORD = _get("WAKE_WORD", "hey_jarvis")
WAKE_THRESHOLD = _num("WAKE_THRESHOLD", 0.5, float)
WHISPER_MODEL = _get("WHISPER_MODEL", "base")
WHISPER_LANG = _get("WHISPER_LANG") or None
MAX_RECORD_SEC = _num("MAX_RECORD_SEC", 15)
SILENCE_SEC = _num("SILENCE_SEC", 1.2, float)
VAD_MIN_RMS = _num("VAD_MIN_RMS", 400, float)

# --- resource management (8GB machine!) ---
BROWSER_CHANNEL = _get("BROWSER_CHANNEL", "msedge")
BROWSER_HEADLESS = _bool("BROWSER_HEADLESS", False)
BROWSER_IDLE_SEC = _num("BROWSER_IDLE_SEC", 180)
MODEL_IDLE_SEC = _num("MODEL_IDLE_SEC", 300)

# --- email ---
SMTP_HOST = _get("SMTP_HOST", "smtp.gmail.com")
SMTP_USER = _get("SMTP_USER")
SMTP_PASSWORD = _get("SMTP_PASSWORD")
