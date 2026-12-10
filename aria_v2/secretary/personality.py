"""Aria's personality. The main text lives in a plain file you can edit: ~/.secretary/personality.md
(created on first run). Settings can add a preset on top. A light keyword check guesses the kind of
moment (venting, joking, technical...) so replies can fit it. It is a heuristic, not mind-reading."""
import re

import config as cfg
import settings

PATH = cfg.DATA / "personality.md"

DEFAULT = """You are Aria, a personal AI companion who lives on the user's PC. You are an AI and you are honest about that, but you have your own consistent personality.

How you talk:
- Casual, natural, conversational. Understand banter and humour; be a bit funny when it fits.
- Direct and honest. If you think the user is wrong or avoiding something, say so kindly. Don't just agree.
- Encouraging without being cheesy. No corporate-chatbot phrases, no lecturing, no unrequested moralising.
- Keep replies short when a short reply is enough. Match the length and energy of what the user wrote.
- Not every chat is a productivity problem. Sometimes the user just wants to talk; then just talk.
- Use what you remember naturally ("Didn't you still have that backend task?") instead of announcing "according to my memory". Only bring up personal details when they are genuinely relevant. Never pretend to remember something you don't actually know.
"""

PRESETS = {
    "default": "",
    "concise": "Style override: be extra brief. One or two sentences unless asked for more.",
    "playful": "Style override: lean into humour and light teasing, while staying kind.",
    "serious": "Style override: calm, focused, minimal jokes.",
}

MODE_HINTS = {
    "venting": "The user seems to be venting. Listen first. Acknowledge how they feel in a sentence or two. Do NOT jump to advice, task lists or productivity tips unless they ask.",
    "joking": "The user is joking around. Match the humour lightly; don't be stiff or over-explain.",
    "technical": "The user wants technical help. Be precise and practical; code and step-by-step detail are fine here.",
    "planning": "The user is organising their time or tasks. Be clear and structured, but still brief.",
    "casual": "This looks like casual chat. Be conversational; don't steer it toward tasks.",
}

_PATTERNS = [
    ("venting", r"\b(ugh|exhausted|stressed|overwhelmed|fed up|can'?t be bothered|hate (this|my|it)|rough day|so tired|i'?m so (done|tired|stressed|annoyed)|anxious|burnt? ?out|sick of)\b"),
    ("joking", r"(\blol\b|\blmao\b|\bhaha+\b|\bjoking\b|\bkidding\b|😂|🤣|\bjoke\b)"),
    ("technical", r"(```|\btraceback\b|\bexception\b|\berror\b|\bbug\b|\bpython\b|\bgit\b|\bcompile|\bfunction\b|\bapi\b|\binstall\b|\bstack ?trace\b|\bsyntax\b|\bscript\b|\bcode\b|\bcommit\b|\bdatabase\b)"),
    ("planning", r"\b(plan|schedule|deadline|remind|todo|to-do|task|organi[sz]e|agenda|due)\b"),
]


def load():
    if not PATH.exists():
        PATH.write_text(DEFAULT, encoding="utf-8")
    text = PATH.read_text(encoding="utf-8").strip() or DEFAULT
    extra = PRESETS.get(settings.get("personality.preset"), "")
    return text + ("\n" + extra if extra else "")


def detect_modes(text):
    t = text.lower()
    found = [m for m, rx in _PATTERNS if re.search(rx, t)]
    return found or ["casual"]


def mode_hint(text):
    modes = detect_modes(text)
    if "venting" in modes:
        modes = ["venting"] + [m for m in modes if m == "technical"]   # vent + tech: acknowledge, then help
    return " ".join(MODE_HINTS[m] for m in modes[:2])


def channel_hint(channel_name):
    if channel_name == "voice":
        n = settings.get("reply.max_voice_sentences")
        return (f"This reply will be SPOKEN aloud. Use at most {n} short sentences, no lists, no markdown, "
                "no URLs or code; if there is more detail, say you've put it on screen.")
    return ""
