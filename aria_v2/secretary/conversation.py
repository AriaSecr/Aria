"""One conversation across every channel (typing, Telegram, voice), saved so Aria can pick up where you
left off after a restart, and searchable so it can find "that thing we talked about".
Only what you and Aria said is stored - never web pages or tool output. Turn it off with the setting
`conversation.save` (incognito): the chat then stays in memory only for this session."""
from collections import deque
from datetime import datetime

import db
import settings

_session = deque(maxlen=60)
_seeded = False


def _seed():
    global _seeded
    if _seeded:
        return
    _seeded = True
    if settings.get("conversation.save"):
        rows = db.rows("SELECT role, content FROM messages ORDER BY id DESC LIMIT 24")
        for r in reversed(rows):
            _session.append({"role": r["role"], "content": r["content"]})


def add(channel, role, content):
    _seed()
    _session.append({"role": role, "content": content})
    if settings.get("conversation.save"):
        db.execute("INSERT INTO messages(ts, channel, role, content) VALUES (?,?,?,?)",
                   (datetime.now().isoformat(timespec="seconds"), channel, role, content))


def recent(turns=6):
    _seed()
    return list(_session)[-turns * 2:]


def search(query, k=5):
    import re
    toks = [t for t in re.findall(r"[A-Za-z0-9]{3,}", query.lower())][:10]
    if not toks:
        return []
    q = " OR ".join(f'"{t}"' for t in toks)
    try:
        return db.rows("SELECT m.ts, m.role, m.content FROM messages_fts f JOIN messages m ON m.id=f.rowid "
                       "WHERE messages_fts MATCH ? ORDER BY rank LIMIT ?", (q, k))
    except Exception:
        return []


def reset_session():
    _session.clear()
    global _seeded
    _seeded = True


def delete_all_saved():
    """Only ever called by an explicit user command (/forget-chats)."""
    db.execute("DELETE FROM messages")
    db.execute("INSERT INTO messages_fts(messages_fts) VALUES ('rebuild')")
    reset_session()
