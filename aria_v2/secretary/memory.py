"""Long-term memory v2.

- Your human-editable profile.md is still loaded into every chat.
- Facts live in the `memories` table with a category, searchable with stemmed full-text search
  ("flight" finds "flights"). Old memories were copied in by the migration; the old table is untouched.
- Near-duplicates are detected before saving, so memory does not fill with repeats.
"""
import re
from datetime import datetime

import config as cfg
import db

CATEGORIES = ["profile", "preference", "goal", "project", "routine", "event", "commitment", "other"]
DUPLICATE_AT = 0.80    # this similar or more = the same memory (not saved again)
SIMILAR_AT = 0.50      # between this and DUPLICATE_AT = "looks related", ask before saving a second one
MAX_LEN = 500

STOP = set("the and for with that this what when where which who how you your are was were have has had "
           "can could would should about from into over just like want need please tell make get did does "
           "its not but all any our their them they she him her his out too very user aria "
           "is am to of in on at an be as or if so do my me it i a by up we he us".split())


def _stem(w):
    for suf in ("ing", "ed", "es", "s"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            return w[:-len(suf)]
    return w


def _tokens(text):
    out = set()
    for t in re.findall(r"[a-z0-9]+", text.lower()):
        s = _stem(t)
        if len(t) > 1 and t not in STOP and s not in STOP:    # filter AFTER stemming too ("likes" -> "like")
            out.add(s)
    return out


def similarity(a, b):
    ta, tb = _tokens(a), _tokens(b)
    return len(ta & tb) / len(ta | tb) if ta and tb else 0.0


def _now():
    return datetime.now().isoformat(timespec="seconds")


def check(text):
    """('duplicate'|'similar'|'new', best_matching_row_or_None)"""
    best, best_score = None, 0.0
    for r in db.rows("SELECT id, text, category FROM memories"):
        s = similarity(text, r["text"])
        if s > best_score:
            best, best_score = r, s
    if best_score >= DUPLICATE_AT:
        return "duplicate", best
    if best_score >= SIMILAR_AT:
        return "similar", best
    return "new", None


def add(text, category="other", always=False, source="user"):
    text = " ".join(text.split())
    if not text:
        raise ValueError("Nothing to remember.")
    if len(text) > MAX_LEN:
        raise ValueError(f"Memory is too long ({len(text)} chars; max {MAX_LEN}). Make it one short fact.")
    if category not in CATEGORIES:
        raise ValueError(f"Unknown category '{category}'. Use one of: {', '.join(CATEGORIES)}")
    rid = db.execute("INSERT INTO memories(text, category, created, updated, source) VALUES (?,?,?,?,?)",
                     (text, category, _now(), _now(), source))
    if always:
        with open(cfg.PROFILE_PATH, "a", encoding="utf-8") as f:
            f.write(f"\n- {text}")
    return rid


def update(rid, text, category=None):
    text = " ".join(text.split())
    if not text or len(text) > MAX_LEN:
        raise ValueError("Memory text must be 1-500 characters.")
    if category and category not in CATEGORIES:
        raise ValueError(f"Unknown category '{category}'.")
    n = db.execute_rowcount("UPDATE memories SET text=?, category=COALESCE(?, category), updated=? WHERE id=?",
                            (text, category, _now(), rid))
    return n > 0


def remove(rid):
    return db.execute_rowcount("DELETE FROM memories WHERE id=?", (rid,)) > 0


def get(rid):
    r = db.rows("SELECT * FROM memories WHERE id=?", (rid,))
    return r[0] if r else None


def list_all(category=None, limit=100):
    if category:
        return db.rows("SELECT * FROM memories WHERE category=? ORDER BY id DESC LIMIT ?", (category, limit))
    return db.rows("SELECT * FROM memories ORDER BY id DESC LIMIT ?", (limit,))


def search(text, k=5):
    toks = [t for t in re.findall(r"[A-Za-z0-9]{3,}", text.lower()) if t not in STOP][:12]
    if not toks:
        return []
    q = " OR ".join(f'"{t}"' for t in toks)
    try:
        return db.rows("SELECT m.id, m.text, m.category FROM memories_fts f JOIN memories m ON m.id=f.rowid "
                       "WHERE memories_fts MATCH ? ORDER BY rank LIMIT ?", (q, k))
    except Exception:
        return []


def profile():
    return cfg.PROFILE_PATH.read_text(encoding="utf-8")[:cfg.PROFILE_MAX_CHARS]
