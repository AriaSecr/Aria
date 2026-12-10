"""User-changeable settings stored in the database (no source editing needed).
Each setting has a type, default, description, and a flag for privacy-sensitive ones: changing those
always asks for your confirmation when Aria is the one making the change."""
import re

import db

# key: (type, default, description, sensitive, choices)
SCHEMA = {
    "personality.preset":     ("choice", "default", "Overall style: default, concise, playful or serious", False, ["default", "concise", "playful", "serious"]),
    "reply.max_voice_sentences": ("int", 3, "Longest spoken reply, in sentences", False, None),
    "conversation.save":      ("bool", True, "Keep a searchable log of our chats (off = incognito)", False, None),
    "memory.ask_before_saving": ("bool", True, "Ask before saving a new memory", False, None),
    "proactive.enabled":      ("bool", False, "Let Aria send occasional nudges and check-ins", False, None),
    "proactive.max_per_day":  ("int", 4, "Maximum nudges per day", False, None),
    "proactive.min_gap_minutes": ("int", 90, "Minimum minutes between nudges", False, None),
    "proactive.categories":   ("str", "deadlines,followups,routines,briefing,focus", "Allowed nudge types (comma list)", False, None),
    "quiet.start":            ("time", "22:30", "Quiet hours start (HH:MM) - no nudges", False, None),
    "quiet.end":              ("time", "08:00", "Quiet hours end (HH:MM)", False, None),
    "reminders.hold_in_quiet": ("bool", False, "Hold your own reminders until quiet hours end", False, None),
    "notify.mode":            ("choice", "desktop", "Where nudges appear: desktop, voice or both", False, ["desktop", "voice", "both"]),
    "notify.telegram":        ("bool", True, "Also send nudges to Telegram (if configured)", False, None),
    "briefing.enabled":       ("bool", False, "Send a daily briefing automatically", False, None),
    "briefing.time":          ("time", "08:30", "Daily briefing time (HH:MM)", False, None),
    "briefing.weather":       ("bool", False, "Include weather (needs internet + latitude/longitude)", False, None),
    "briefing.lat":           ("str", "", "Latitude for weather, e.g. 51.5072", False, None),
    "briefing.lon":           ("str", "", "Longitude for weather, e.g. -0.1276", False, None),
    "confirm.extra_tools":    ("str", "", "Tools that ALWAYS need your approval (comma list of tool names)", False, None),
    "llm.local_only":         ("bool", False, "Only use local models (nothing leaves your laptop)", True, None),
    "voice.enabled":          ("bool", False, "Enable microphone / voice conversation", True, None),
    "voice.mode":             ("choice", "push_to_talk", "push_to_talk, continuous or wake_word", False, ["push_to_talk", "continuous", "wake_word"]),
    "voice.mic_device":       ("str", "", "Microphone device number or name (blank = default)", False, None),
    "voice.speaker_voice":    ("str", "", "Voice name (Piper voice, or blank for default)", False, None),
    "voice.speed":            ("float", 1.0, "Speaking speed (0.7 slow - 1.5 fast)", False, None),
    "voice.barge_in":         ("bool", False, "Let you interrupt Aria by speaking (use headphones!)", False, None),
    "voice.stt_model":        ("str", "base.en", "Speech recognition model (tiny.en, base.en, small.en)", False, None),
    "camera.enabled":         ("bool", False, "Allow the webcam to be used (each use still asks)", True, None),
    "camera.index":           ("int", 0, "Which camera to use", False, None),
    "screen.enabled":         ("bool", False, "Allow screenshots to be analysed (each use still asks)", True, None),
    "vision.model":           ("str", "moondream", "Local Ollama vision model", False, None),
    "vision.endpoint":        ("str", "http://localhost:11434", "Ollama address (must be on this computer)", True, None),
    "awareness.enabled":      ("bool", False, "Let Aria see which app/window is active (never recorded)", True, None),
    "focus.default_minutes":  ("int", 25, "Default focus session length", False, None),
}


def _coerce(key, raw):
    typ, default, _desc, _sens, choices = SCHEMA[key]
    s = str(raw).strip()
    if typ == "bool":
        if s.lower() in ("1", "true", "yes", "on"):
            return True
        if s.lower() in ("0", "false", "no", "off"):
            return False
        raise ValueError(f"{key} must be on/off")
    if typ == "int":
        return int(s)
    if typ == "float":
        return float(s)
    if typ == "time":
        m = re.fullmatch(r"(\d{1,2}):(\d{2})", s)
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            raise ValueError(f"{key} must look like 22:30")
        return f"{int(m.group(1)):02d}:{m.group(2)}"
    if typ == "choice":
        if s.lower() not in choices:
            raise ValueError(f"{key} must be one of: {', '.join(choices)}")
        return s.lower()
    return s


def get(key):
    if key not in SCHEMA:
        raise KeyError(f"unknown setting '{key}'")
    r = db.rows("SELECT value FROM settings WHERE key=?", (key,))
    if r:
        try:
            return _coerce(key, r[0]["value"])
        except ValueError:
            pass
    return SCHEMA[key][1]


def set_value(key, raw):
    if key not in SCHEMA:
        raise KeyError(f"unknown setting '{key}'")
    value = _coerce(key, raw)
    db.execute("INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (key, str(value)))
    return value


def reset(key):
    db.execute("DELETE FROM settings WHERE key=?", (key,))


def is_sensitive(key):
    return key in SCHEMA and SCHEMA[key][3]


def describe_all(prefix=""):
    out = []
    for k, (typ, default, desc, sens, choices) in SCHEMA.items():
        if k.startswith(prefix):
            out.append({"key": k, "value": get(k), "default": default, "description": desc,
                        "type": typ, "sensitive": sens, "choices": choices})
    return out


def validate(key, raw):
    """Check/convert a value without saving it (raises ValueError)."""
    if key not in SCHEMA:
        raise KeyError(f"unknown setting '{key}'")
    return _coerce(key, raw)
