"""Connection and schema helpers split from the legacy database module."""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from pathlib import Path

WAL_CHECKPOINT_INTERVAL = 100

_shared_read_conn = None
_shared_read_db_path = None
_shared_read_thread_id = None
_read_snapshots = threading.local()


class TrackedConnection(sqlite3.Connection):
    """SQLite connection subclass that can keep lightweight runtime state."""


def validate_database_file(path) -> None:
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        if not connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name IN ('activity_sessions','activity_logs')"
        ).fetchone():
            raise ValueError("该文件不包含 DayLens 记录表。")


def snapshot_database(source, destination) -> None:
    """Copy committed SQLite data, including WAL transactions, into a new file."""
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError(destination)
    uri = Path(source).resolve().as_uri() + "?mode=ro"
    deadline = time.monotonic() + 15

    def check_deadline(_status, _remaining, _total):
        if time.monotonic() > deadline:
            raise TimeoutError("数据库正在忙，备份将在稍后重试。")

    with closing(sqlite3.connect(uri, uri=True, timeout=3)) as original:
        with closing(sqlite3.connect(destination)) as copied:
            original.backup(copied, pages=256, progress=check_deadline)
            if copied.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise ValueError("备份未通过数据库完整性检查。")
    validate_database_file(destination)


SCHEMA = """
CREATE TABLE IF NOT EXISTS activity_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    date TEXT NOT NULL,
    process_name TEXT,
    exe_path TEXT,
    window_title TEXT,
    category_key TEXT,
    category_name TEXT,
    active_rule TEXT,
    is_user_active INTEGER,
    is_effective INTEGER,
    idle_seconds REAL,
    duration_seconds INTEGER
);

CREATE TABLE IF NOT EXISTS activity_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    date TEXT NOT NULL,
    process_name TEXT,
    exe_path TEXT,
    window_title TEXT,
    normalized_title TEXT,
    category_key TEXT,
    category_name TEXT,
    active_rule TEXT,
    duration_seconds INTEGER DEFAULT 0,
    effective_seconds INTEGER DEFAULT 0,
    engaged_seconds INTEGER DEFAULT 0,
    passive_seconds INTEGER DEFAULT 0,
    metric_version TEXT DEFAULT 'legacy',
    classification_version TEXT DEFAULT 'legacy',
    classification_policy_version TEXT,
    classification_source TEXT,
    idle_seconds INTEGER DEFAULT 0,
    switch_reason TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS daily_summary (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    category_key TEXT,
    category_name TEXT,
    process_name TEXT,
    total_seconds INTEGER,
    effective_seconds INTEGER,
    idle_seconds INTEGER
);

CREATE INDEX IF NOT EXISTS idx_activity_date ON activity_logs(date);
CREATE INDEX IF NOT EXISTS idx_activity_category ON activity_logs(category_key);
CREATE INDEX IF NOT EXISTS idx_sessions_date ON activity_sessions(date);
CREATE INDEX IF NOT EXISTS idx_sessions_category ON activity_sessions(category_key);
CREATE INDEX IF NOT EXISTS idx_sessions_session_id ON activity_sessions(session_id);
CREATE INDEX IF NOT EXISTS idx_sessions_start_time ON activity_sessions(start_time);
CREATE INDEX IF NOT EXISTS idx_sessions_spanning_end ON activity_sessions(end_time)
WHERE substr(start_time, 1, 10) <> substr(end_time, 1, 10);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS activity_day_revisions (
    date TEXT PRIMARY KEY,
    revision INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS custom_rules (
    category_key TEXT PRIMARY KEY,
    display_name TEXT,
    active_rule TEXT,
    process_names TEXT,
    title_keywords TEXT,
    title_patterns TEXT DEFAULT '',
    process_names_mode TEXT DEFAULT 'inherit',
    title_keywords_mode TEXT DEFAULT 'inherit',
    title_patterns_mode TEXT DEFAULT 'inherit'
);

CREATE TABLE IF NOT EXISTS poetry_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    author TEXT NOT NULL,
    content TEXT NOT NULL UNIQUE,
    origin TEXT,
    category TEXT
);
CREATE INDEX IF NOT EXISTS idx_poetry_author ON poetry_lines(author);
"""


class ReadConnectionContext:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self.conn = None
        self.own = False

    def __enter__(self):
        pinned = getattr(_read_snapshots, "connections", {}).get(str(self.db_path))
        if pinned is not None:
            self.conn = pinned
        elif (
            _shared_read_conn is not None
            and _shared_read_db_path == self.db_path
            and _shared_read_thread_id == threading.get_ident()
        ):
            self.conn = _shared_read_conn
        else:
            self.conn = sqlite3.connect(self.db_path)
            self.conn.row_factory = sqlite3.Row
            self.own = True
        return self.conn

    def __exit__(self, *args):
        if self.own and self.conn is not None:
            self.conn.close()
        return False


def init_shared_read_conn(db_path: str) -> None:
    global _shared_read_conn, _shared_read_db_path, _shared_read_thread_id
    if _shared_read_conn is not None and _shared_read_db_path != db_path:
        _shared_read_conn.close()
        _shared_read_conn = None
    if _shared_read_conn is None:
        _shared_read_conn = sqlite3.connect(db_path)
        _shared_read_conn.row_factory = sqlite3.Row
        _shared_read_conn.execute("PRAGMA journal_mode=WAL")
        _shared_read_db_path = db_path
        _shared_read_thread_id = threading.get_ident()


def close_shared_read_conn() -> None:
    global _shared_read_conn, _shared_read_db_path, _shared_read_thread_id
    if _shared_read_conn:
        _shared_read_conn.close()
        _shared_read_conn = None
        _shared_read_db_path = None
        _shared_read_thread_id = None


def read_conn(db_path: str) -> ReadConnectionContext:
    return ReadConnectionContext(db_path)


@contextmanager
def read_snapshot(db_path: str):
    """Pin nested repository reads on this thread to one SQLite snapshot."""
    key = str(db_path)
    connections = getattr(_read_snapshots, "connections", None)
    if connections is None:
        connections = _read_snapshots.connections = {}
    if key in connections:
        yield connections[key]
        return
    with read_conn(db_path) as conn:
        conn.execute("SAVEPOINT daylens_read_snapshot")
        connections[key] = conn
        try:
            yield conn
        finally:
            connections.pop(key)
            conn.execute("RELEASE daylens_read_snapshot")


def wal_checkpoint(conn) -> None:
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except sqlite3.OperationalError:
        pass


def maybe_checkpoint(conn) -> None:
    conn._commit_count = getattr(conn, "_commit_count", 0) + 1
    if conn._commit_count % WAL_CHECKPOINT_INTERVAL == 0:
        wal_checkpoint(conn)


def recover_stale_wal(
    db_path: str,
    *,
    busy_timeout_ms: int = 5000,
) -> None:
    wal_path = db_path + "-wal"
    if not os.path.exists(wal_path):
        return
    conn = None
    try:
        bounded_timeout = max(0, int(busy_timeout_ms))
        conn = sqlite3.connect(
            db_path,
            timeout=bounded_timeout / 1000.0,
        )
        conn.execute(f"PRAGMA busy_timeout={bounded_timeout}")
        conn.execute("PRAGMA journal_mode=WAL")
        rows = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        if rows:
            busy, _, _ = rows
            if busy == 0:
                conn.close()
    except sqlite3.OperationalError:
        pass
    finally:
        try:
            if conn is not None:
                conn.close()
        except Exception:
            pass


def init_db(db_path: str, *, busy_timeout_ms: int = 5000):
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    bounded_timeout = max(0, int(busy_timeout_ms))
    recover_stale_wal(db_path, busy_timeout_ms=bounded_timeout)
    conn = sqlite3.connect(
        db_path,
        factory=TrackedConnection,
        timeout=bounded_timeout / 1000.0,
    )
    try:
        deadline = time.monotonic() + bounded_timeout / 1000.0
        conn.execute(f"PRAGMA busy_timeout={bounded_timeout}")
        _enable_wal(conn, deadline)
        conn.execute("PRAGMA synchronous=NORMAL")
        remaining_ms = max(0, int((deadline - time.monotonic()) * 1000))
        conn.execute(f"PRAGMA busy_timeout={remaining_ms}")
        with conn:
            # executescript can commit a pending transaction. Acquire the write
            # lock inside the script, before any schema or migration reads.
            conn.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
            _run_migrations(conn)
            _ensure_runtime_indexes(conn)
            _ensure_activity_revision_triggers(conn)
        conn.execute(f"PRAGMA busy_timeout={bounded_timeout}")
        conn._commit_count = 0
        return conn
    except BaseException:
        conn.close()
        raise


def _enable_wal(conn, deadline: float) -> None:
    # Two cold connections can race while switching the journal mode. SQLite
    # can return busy immediately here, before the write transaction starts.
    while True:
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError as error:
            remaining = deadline - time.monotonic()
            if str(error) != "database is locked" or remaining <= 0:
                raise
            time.sleep(min(0.01, remaining))
            remaining_ms = max(0, int((deadline - time.monotonic()) * 1000))
            conn.execute(f"PRAGMA busy_timeout={remaining_ms}")


def _run_migrations(conn) -> None:
    """Apply idempotent schema upgrades without rewriting user data."""
    row = conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
    version = int(row[0]) if row and str(row[0]).isdigit() else 0
    if version < 1:
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_date_category ON activity_sessions(date, category_key)")
        conn.execute(
            "INSERT INTO schema_meta(key, value) VALUES('schema_version', '1') "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
        )
        version = 1
    if version < 2:
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(custom_rules)").fetchall()
        }
        if "title_patterns" not in columns:
            conn.execute(
                "ALTER TABLE custom_rules "
                "ADD COLUMN title_patterns TEXT DEFAULT ''"
            )
        conn.execute(
            "INSERT INTO schema_meta(key, value) VALUES('schema_version', '2') "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
        )
        version = 2
    if version < 3:
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(custom_rules)").fetchall()
        }
        for column in (
            "process_names_mode",
            "title_keywords_mode",
            "title_patterns_mode",
        ):
            if column not in columns:
                conn.execute(
                    f"ALTER TABLE custom_rules "
                    f"ADD COLUMN {column} TEXT DEFAULT 'inherit'"
                )
        # Legacy title lists had no way to distinguish explicit empty from
        # missing. Preserve non-empty overrides and let empty values inherit.
        # Legacy process lists already had replacement semantics, so preserve
        # removals conservatively across the schema upgrade.
        conn.execute(
            "UPDATE custom_rules SET process_names_mode = 'replace'"
        )
        conn.execute(
            "UPDATE custom_rules SET title_keywords_mode = "
            "CASE WHEN COALESCE(title_keywords, '') <> '' "
            "THEN 'replace' ELSE 'inherit' END"
        )
        conn.execute(
            "UPDATE custom_rules SET title_patterns_mode = "
            "CASE WHEN COALESCE(title_patterns, '') <> '' "
            "THEN 'replace' ELSE 'inherit' END"
        )
        conn.execute(
            "INSERT INTO schema_meta(key, value) VALUES('schema_version', '3') "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
        )
        version = 3
    if version < 4:
        columns = {
            row[1]
            for row in conn.execute(
                "PRAGMA table_info(activity_sessions)"
            ).fetchall()
        }
        column_definitions = {
            "engaged_seconds": "INTEGER DEFAULT 0",
            "passive_seconds": "INTEGER DEFAULT 0",
            "metric_version": "TEXT DEFAULT 'legacy'",
            "classification_version": "TEXT DEFAULT 'legacy'",
        }
        for column, definition in column_definitions.items():
            if column not in columns:
                conn.execute(
                    f"ALTER TABLE activity_sessions "
                    f"ADD COLUMN {column} {definition}"
                )
        conn.execute(
            "INSERT INTO schema_meta(key, value) VALUES('schema_version', '4') "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
        )
        version = 4
    if version < 5:
        columns = {
            row[1]
            for row in conn.execute(
                "PRAGMA table_info(activity_sessions)"
            ).fetchall()
        }
        for column in ("classification_policy_version", "classification_source"):
            if column not in columns:
                conn.execute(
                    f"ALTER TABLE activity_sessions ADD COLUMN {column} TEXT"
                )
        conn.execute(
            "INSERT INTO schema_meta(key, value) VALUES('schema_version', '5') "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
        )
        version = 5


def _ensure_runtime_indexes(conn) -> None:
    """Create indexes that depend on columns added by migrations."""
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_sessions_engaged_work_date "
        "ON activity_sessions(date DESC) "
        "WHERE engaged_seconds > 0 AND category_key IN "
        "('ai_tools','coding','creative','office','reading')"
    )


    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_sessions_valid_engaged_work_date_v2 "
        "ON activity_sessions(date DESC) "
        "WHERE typeof(engaged_seconds) = 'integer' "
        "AND engaged_seconds > 0 "
        "AND metric_version = 'attention-v1' "
        "AND category_key IN "
        "('ai_tools','coding','creative','office','reading') "
        "AND typeof(duration_seconds) = 'integer' AND duration_seconds >= 0 "
        "AND typeof(effective_seconds) = 'integer' AND effective_seconds >= 0 "
        "AND typeof(passive_seconds) = 'integer' AND passive_seconds >= 0 "
        "AND typeof(idle_seconds) = 'integer' AND idle_seconds >= 0 "
        "AND duration_seconds = engaged_seconds + passive_seconds + idle_seconds "
        "AND effective_seconds = engaged_seconds + passive_seconds"
    )


def _ensure_activity_revision_triggers(conn) -> None:
    # The affected date changes in the same transaction as the activity row.
    bump = (
        "INSERT INTO activity_day_revisions(date, revision)"
        " VALUES ({row}.date, 1)"
        " ON CONFLICT(date) DO UPDATE SET revision = revision + 1;"
    )
    for table in ("activity_sessions", "activity_logs"):
        for event, row in (("insert", "NEW"), ("update", "NEW"), ("delete", "OLD")):
            conn.execute(
                f"CREATE TRIGGER IF NOT EXISTS dl_{table}_{event}_revision "
                f"AFTER {event} ON {table} WHEN {row}.date IS NOT NULL "
                f"BEGIN {bump.format(row=row)} END"
            )
        conn.execute(
            f"CREATE TRIGGER IF NOT EXISTS dl_{table}_move_revision "
            f"AFTER UPDATE OF date ON {table} WHEN OLD.date IS NOT NULL AND OLD.date IS NOT NEW.date "
            f"BEGIN {bump.format(row='OLD')} END"
        )
        # SQLite REPLACE skips the DELETE trigger on default direct connections.
        # The incoming row's prior date still needs invalidation when IDs collide.
        conn.execute(
            f"CREATE TRIGGER IF NOT EXISTS dl_{table}_replace_revision "
            f"BEFORE INSERT ON {table} BEGIN "
            "INSERT INTO activity_day_revisions(date, revision) "
            f"SELECT date, 1 FROM {table} WHERE id = NEW.id "
            "AND date IS NOT NULL AND date IS NOT NEW.date "
            "ON CONFLICT(date) DO UPDATE SET revision = revision + 1; END"
        )
    conn.execute(
        "INSERT OR IGNORE INTO schema_meta(key, value) "
        "VALUES ('activity_revision_epoch', lower(hex(randomblob(16))))"
    )


def close_db(conn) -> None:
    if conn is None:
        return
    try:
        wal_checkpoint(conn)
        conn.close()
    except Exception:
        pass
