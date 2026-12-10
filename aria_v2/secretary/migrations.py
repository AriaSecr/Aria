"""Database migrations. RULES: additive only (new tables / new columns), never drop or rewrite your
data, and always take a backup copy of the database file before changing anything.

Your existing tables (reminders, events, facts) are kept exactly as they are. Old memories are COPIED
into the new `memories` table; the old `facts` table is left untouched as a safety net."""
import sqlite3
import time
from pathlib import Path

MIGRATIONS = []   # (version, description, [sql statements])


def migration(version, description):
    def deco(fn):
        MIGRATIONS.append((version, description, fn))
        return fn
    return deco


def _cols(conn, table):
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _has(conn, name):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name=?", (name,)).fetchone() is not None


def _add_col(conn, table, col, decl):
    if col not in _cols(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")


@migration(1, "base tables: reminders, events, facts")
def m1(c):
    c.execute("CREATE TABLE IF NOT EXISTS reminders(id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT, due TEXT, "
              "repeat TEXT DEFAULT '', done INTEGER DEFAULT 0)")
    c.execute("CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, start TEXT, "
              "end TEXT, notes TEXT DEFAULT '')")
    c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS facts USING fts5(text, created UNINDEXED)")


@migration(2, "reminders: category, task link, snooze count, fired time")
def m2(c):
    _add_col(c, "reminders", "category", "TEXT DEFAULT 'reminder'")
    _add_col(c, "reminders", "task_id", "INTEGER")
    _add_col(c, "reminders", "snoozed_count", "INTEGER DEFAULT 0")
    _add_col(c, "reminders", "fired_at", "TEXT")


@migration(3, "memories v2: categories, de-duplication support, stemmed full-text search; copy old facts")
def m3(c):
    c.execute("CREATE TABLE IF NOT EXISTS memories(id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL, "
              "category TEXT DEFAULT 'other', importance INTEGER DEFAULT 3, created TEXT, updated TEXT, "
              "source TEXT DEFAULT 'user')")
    c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(text, content='memories', "
              "content_rowid='id', tokenize='porter unicode61')")
    c.execute("CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN "
              "INSERT INTO memories_fts(rowid, text) VALUES (new.id, new.text); END")
    c.execute("CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN "
              "INSERT INTO memories_fts(memories_fts, rowid, text) VALUES ('delete', old.id, old.text); END")
    c.execute("CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN "
              "INSERT INTO memories_fts(memories_fts, rowid, text) VALUES ('delete', old.id, old.text); "
              "INSERT INTO memories_fts(rowid, text) VALUES (new.id, new.text); END")
    if _has(c, "facts"):   # copy, never move: the old table stays as a safety net
        c.execute("INSERT INTO memories(text, category, created, updated, source) "
                  "SELECT text, 'other', created, created, 'migrated' FROM facts")


@migration(4, "settings and conversation log")
def m4(c):
    c.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, channel TEXT, "
              "role TEXT, content TEXT)")
    c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(content, content='messages', "
              "content_rowid='id', tokenize='porter unicode61')")
    c.execute("CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN "
              "INSERT INTO messages_fts(rowid, content) VALUES (new.id, new.content); END")


@migration(5, "tasks, projects, focus sessions, routines, proactive log")
def m5(c):
    c.execute("CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, "
              "notes TEXT DEFAULT '', status TEXT DEFAULT 'todo', priority TEXT DEFAULT 'normal', due TEXT, "
              "due_has_time INTEGER DEFAULT 0, created TEXT, updated TEXT, completed TEXT, "
              "postponed_count INTEGER DEFAULT 0, project_id INTEGER)")
    c.execute("CREATE TABLE IF NOT EXISTS projects(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, "
              "objective TEXT DEFAULT '', status TEXT DEFAULT 'active', summary TEXT DEFAULT '', "
              "next_steps TEXT DEFAULT '', decisions TEXT DEFAULT '[]', problems TEXT DEFAULT '[]', "
              "files TEXT DEFAULT '[]', deadline TEXT, last_worked TEXT, created TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS focus_sessions(id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER, "
              "label TEXT, started TEXT, ends_at TEXT, ended_at TEXT, completed INTEGER, notified INTEGER DEFAULT 0)")
    c.execute("CREATE TABLE IF NOT EXISTS routines(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, "
              "description TEXT DEFAULT '', days TEXT DEFAULT 'daily', time TEXT, enabled INTEGER DEFAULT 1, "
              "last_nudged TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS proactive_log(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, kind TEXT, "
              "ref TEXT, text TEXT)")


def current_version(conn):
    if not _has(conn, "schema_version"):
        return 0
    row = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
    return row[0] or 0


def backup(db_path, backup_dir, tag):
    """Consistent copy of the database using SQLite's own backup API. Backups are never auto-deleted."""
    backup_dir = Path(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    dest = backup_dir / f"secretary-{time.strftime('%Y%m%d-%H%M%S')}-{tag}.db"
    src, dst = sqlite3.connect(str(db_path)), sqlite3.connect(str(dest))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return dest


def run(conn, db_path, backup_dir):
    """Apply pending migrations. Returns the backup path if one was taken, else None."""
    conn.execute("CREATE TABLE IF NOT EXISTS schema_version(version INTEGER, applied TEXT, description TEXT)")
    have = current_version(conn)
    pending = [m for m in sorted(MIGRATIONS, key=lambda m: m[0]) if m[0] > have]
    if not pending:
        return None
    made = None
    has_user_data = any(_has(conn, t) for t in ("reminders", "facts", "events"))
    if has_user_data:   # an existing database: protect it before touching anything
        made = backup(db_path, backup_dir, f"before-v{pending[-1][0]}")
    for version, description, fn in pending:
        conn.execute("BEGIN IMMEDIATE")
        try:
            fn(conn)
            conn.execute("INSERT INTO schema_version VALUES (?,?,?)",
                         (version, time.strftime("%Y-%m-%d %H:%M:%S"), description))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    return made
