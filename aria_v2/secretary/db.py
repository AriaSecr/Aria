"""One SQLite database for everything. Schema changes go through migrations.py (backup first)."""
import sqlite3
import threading

import config as cfg
import migrations

_lock = threading.RLock()
PATH = cfg.DATA / "secretary.db"
_conn = sqlite3.connect(PATH, check_same_thread=False, isolation_level=None)
_conn.row_factory = sqlite3.Row
_conn.execute("PRAGMA journal_mode=WAL")
BACKUP_MADE = migrations.run(_conn, PATH, cfg.DATA / "backups")
if BACKUP_MADE:
    print(f"[db] Database upgraded. Backup of your previous data saved to: {BACKUP_MADE}")


def rows(sql, params=()):
    with _lock:
        return _conn.execute(sql, params).fetchall()


def execute(sql, params=()):
    with _lock:
        return _conn.execute(sql, params).lastrowid


def execute_rowcount(sql, params=()):
    with _lock:
        return _conn.execute(sql, params).rowcount


def manual_backup(tag="manual"):
    with _lock:
        return migrations.backup(PATH, cfg.DATA / "backups", tag)
