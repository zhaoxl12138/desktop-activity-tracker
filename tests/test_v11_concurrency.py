from __future__ import annotations

import multiprocessing
import os
import sqlite3
import sys
import threading
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from queue import Queue

import pytest

from daylens.repositories import connection_repository
from daylens.services import report_archive, software_stats_service

from .test_command_handlers_schema_migration import _create_v3_database


DAY = "2026-11-25"
_process_barrier = None


def _rounds(default):
    return int(os.environ.get("DAYLENS_CONCURRENCY_ROUNDS", str(default)))


def _seed(db_path, version=3, *, wal=True):
    _create_v3_database(db_path, DAY)
    with closing(sqlite3.connect(db_path)) as conn:
        if wal:
            conn.execute("PRAGMA journal_mode=WAL")
        if version == 4:
            for column, definition in (
                ("engaged_seconds", "INTEGER DEFAULT 0"),
                ("passive_seconds", "INTEGER DEFAULT 0"),
                ("metric_version", "TEXT DEFAULT 'legacy'"),
                ("classification_version", "TEXT DEFAULT 'legacy'"),
            ):
                conn.execute(f"ALTER TABLE activity_sessions ADD COLUMN {column} {definition}")
            conn.execute(
                "UPDATE activity_sessions SET engaged_seconds=3000, passive_seconds=600, "
                "metric_version='attention-v1', classification_version='manual-v4'"
            )
            conn.execute("UPDATE schema_meta SET value='4' WHERE key='schema_version'")
        conn.commit()


def _read_migrated(conn, original_version=3):
    assert not conn.in_transaction
    assert conn.execute("PRAGMA journal_mode").fetchone() == ("wal",)
    assert conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone() == ("5",)
    assert conn.execute(
        "SELECT session_id, category_key, category_name, normalized_title, SUM(duration_seconds), "
        "SUM(effective_seconds), SUM(idle_seconds), SUM(engaged_seconds), SUM(passive_seconds), "
        "metric_version, classification_version FROM activity_sessions GROUP BY id"
    ).fetchall() == [
        ("v3-session", "coding", "工作学习", "main.py", 3600, 3600, 0,
         *((3000, 600, "attention-v1", "manual-v4") if original_version == 4 else (0, 0, "legacy", "legacy")))
    ]
    names = {row[0] for row in conn.execute("SELECT name FROM sqlite_schema WHERE type IN ('index', 'trigger')")}
    assert {"idx_sessions_valid_engaged_work_date_v2", "dl_activity_sessions_update_revision"} <= names
    return conn.execute("SELECT value FROM schema_meta WHERE key='activity_revision_epoch'").fetchone()[0]


def test_migration_serializes_the_version_and_column_check(tmp_path, monkeypatch):
    """Both pre-fix connections see the same old columns before either can alter them."""
    start = threading.Barrier(2)
    stale_columns = threading.Barrier(2)

    class ColumnProbe(connection_repository.TrackedConnection):
        def execute(self, sql, *args, **kwargs):
            result = super().execute(sql, *args, **kwargs)
            if sql == "PRAGMA table_info(activity_sessions)" and not self.in_transaction:
                rows = result.fetchall()
                stale_columns.wait(timeout=5)
                return _BufferedRows(rows)
            return result

    class _BufferedRows:
        def __init__(self, rows):
            self.rows = rows

        def fetchall(self):
            return self.rows

    monkeypatch.setattr(connection_repository, "TrackedConnection", ColumnProbe)

    def migrate(path):
        start.wait(timeout=5)
        with closing(connection_repository.init_db(str(path))) as conn:
            return _read_migrated(conn)

    with ThreadPoolExecutor(max_workers=2) as pool:
        for round_id in range(_rounds(1)):
            path = tmp_path / f"migration-{round_id}.db"
            _seed(path)
            assert len(set(pool.map(migrate, (path, path), timeout=15))) == 1


def _init_process_barrier(barrier):
    global _process_barrier
    _process_barrier = barrier


def _migrate_in_process(job):
    path, version = job
    _process_barrier.wait(timeout=15)
    with closing(connection_repository.init_db(path)) as conn:
        return _read_migrated(conn, version)


def test_spawned_processes_migrate_v3_and_v4_without_data_loss(tmp_path):
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(2)
    with ProcessPoolExecutor(2, mp_context=context, initializer=_init_process_barrier, initargs=(barrier,)) as pool:
        for round_id in range(_rounds(2)):
            version = 3 + round_id % 2
            path = tmp_path / f"spawn-{round_id}.db"
            _seed(path, version, wal=False)
            job = (str(path), version)
            epochs = list(pool.map(_migrate_in_process, (job, job), timeout=25))
            with closing(connection_repository.init_db(str(path))) as reopened:
                assert epochs == [_read_migrated(reopened, version)] * 2


@pytest.mark.parametrize("failure_sql", ["ADD COLUMN passive_seconds", "idx_sessions_valid_engaged", "_move_revision"])
def test_migration_rolls_back_schema_and_rows_on_failure(tmp_path, monkeypatch, failure_sql):
    path = tmp_path / "rollback.db"
    _seed(path)
    with closing(sqlite3.connect(path)) as conn:
        original = list(conn.iterdump())

    class FailingConnection(connection_repository.TrackedConnection):
        def execute(self, sql, *args, **kwargs):
            if failure_sql in sql:
                raise sqlite3.OperationalError("injected migration failure")
            return super().execute(sql, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(connection_repository, "TrackedConnection", FailingConnection)
        with pytest.raises(sqlite3.OperationalError, match="injected migration failure"):
            connection_repository.init_db(str(path))
    with closing(sqlite3.connect(path)) as conn:
        assert list(conn.iterdump()) == original
    with closing(connection_repository.init_db(str(path))) as conn:
        _read_migrated(conn)


def test_migration_lock_timeout_recovers_after_writer_releases(tmp_path):
    path = tmp_path / "locked.db"
    _seed(path)
    with closing(sqlite3.connect(path)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        started = time.monotonic()
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            connection_repository.init_db(str(path), busy_timeout_ms=35)
        assert time.monotonic() - started < 1
        assert writer.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone() == ("3",)
        writer.rollback()
    with closing(connection_repository.init_db(str(path))) as conn:
        _read_migrated(conn)
        assert conn.execute("PRAGMA busy_timeout").fetchone() == (5000,)


def test_wal_setup_does_not_retry_unrelated_database_errors(tmp_path, monkeypatch):
    path = tmp_path / "invalid.db"
    calls = []

    class InvalidDatabase(connection_repository.TrackedConnection):
        def execute(self, sql, *args, **kwargs):
            if sql == "PRAGMA journal_mode=WAL":
                calls.append(sql)
                raise sqlite3.OperationalError("file is not a database")
            return super().execute(sql, *args, **kwargs)

    monkeypatch.setattr(connection_repository, "TrackedConnection", InvalidDatabase)
    with pytest.raises(sqlite3.OperationalError, match="file is not a database"):
        connection_repository.init_db(str(path))
    assert calls == ["PRAGMA journal_mode=WAL"]


def _copy_in_process(job):
    source, target = job
    _process_barrier.wait(timeout=15)
    software_stats_service._atomic_copy_to_target(source, target)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows named mutex and replacement semantics")
def test_same_target_thread_waits_on_existing_publication_lock(tmp_path, monkeypatch):
    import win32event

    source = tmp_path / "source.csv"
    source.write_bytes(b"new")
    order = Queue()
    wait = win32event.WaitForSingleObject
    replace = os.replace
    current_thread = threading.get_ident()

    def observe_wait(*args):
        if threading.get_ident() != current_thread:
            order.put("wait")
        return wait(*args)

    def observe_replace(*args):
        order.put("replace")
        return replace(*args)

    monkeypatch.setattr(win32event, "WaitForSingleObject", observe_wait)
    monkeypatch.setattr(software_stats_service.os, "replace", observe_replace)
    with ThreadPoolExecutor(max_workers=1) as pool:
        for round_id in range(_rounds(1)):
            target = tmp_path / f"target-{round_id}.csv"
            target.write_bytes(b"original")
            with report_archive.report_path_lock(target, "held by test"):
                update = pool.submit(software_stats_service._atomic_copy_to_target, str(source), str(target))
                assert order.get(timeout=5) == "wait"
                assert target.read_bytes() == b"original"
            update.result(timeout=5)
            assert order.get(timeout=5) == "replace"
            assert target.read_bytes() == b"new"
            assert not list(tmp_path.glob(f".{target.name}.*.tmp"))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows concurrent file replacement")
def test_same_target_process_exports_leave_one_complete_file(tmp_path):
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(2)
    sources = [tmp_path / "first.csv", tmp_path / "second.csv"]
    payloads = [b"a,b\n" * 12000, b"c,d,e\n" * 12000]
    for source, data in zip(sources, payloads):
        source.write_bytes(data)
    with ProcessPoolExecutor(2, mp_context=context, initializer=_init_process_barrier, initargs=(barrier,)) as pool:
        for round_id in range(_rounds(2)):
            target = tmp_path / f"shared-{round_id}.csv"
            target.write_bytes(b"prior export")
            list(pool.map(_copy_in_process, [(str(source), str(target)) for source in sources], timeout=25))
            assert target.read_bytes() in payloads
            assert not list(tmp_path.glob(f".{target.name}.*.tmp"))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows external file sharing")
def test_export_open_in_external_program_fails_without_changing_file(tmp_path):
    import win32con
    import win32file

    source = tmp_path / "new.csv"
    target = tmp_path / "existing.csv"
    source.write_bytes(b"new export")
    target.write_bytes(b"previous export")
    handle = win32file.CreateFile(str(target), win32con.GENERIC_READ, win32con.FILE_SHARE_READ,
                                  None, win32con.OPEN_EXISTING, win32con.FILE_ATTRIBUTE_NORMAL, None)
    try:
        started = time.monotonic()
        with pytest.raises(PermissionError, match="关闭占用"):
            software_stats_service._atomic_copy_to_target(str(source), str(target))
        assert time.monotonic() - started < 2
        assert target.read_bytes() == b"previous export"
        assert not list(tmp_path.glob(".existing.csv.*.tmp"))
    finally:
        handle.Close()
    software_stats_service._atomic_copy_to_target(str(source), str(target))
    assert target.read_bytes() == b"new export"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows external file sharing")
def test_export_recovers_when_a_transient_windows_handle_closes(tmp_path, monkeypatch):
    import win32con
    import win32file

    source = tmp_path / "new.csv"
    target = tmp_path / "existing.csv"
    source.write_bytes(b"new export")
    target.write_bytes(b"previous export")
    observed_denial = threading.Event()
    replace = os.replace

    def observe_replace(*args):
        try:
            replace(*args)
        except PermissionError:
            observed_denial.set()
            raise

    monkeypatch.setattr(software_stats_service.os, "replace", observe_replace)
    with ThreadPoolExecutor(max_workers=1) as pool:
        handle = win32file.CreateFile(str(target), win32con.GENERIC_READ, win32con.FILE_SHARE_READ,
                                      None, win32con.OPEN_EXISTING, win32con.FILE_ATTRIBUTE_NORMAL, None)
        try:
            update = pool.submit(software_stats_service._atomic_copy_to_target, str(source), str(target))
            assert observed_denial.wait(timeout=3)
        finally:
            handle.Close()
        update.result(timeout=3)
    assert target.read_bytes() == b"new export"
    assert not list(tmp_path.glob(".existing.csv.*.tmp"))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows per-path named mutex")
def test_distinct_targets_publish_while_another_path_is_locked(tmp_path):
    source = tmp_path / "source.csv"
    source.write_bytes(b"data")
    unrelated = tmp_path / "other.csv"
    with report_archive.report_path_lock(tmp_path / "busy.csv", "held by test"):
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(software_stats_service._atomic_copy_to_target, str(source), str(unrelated)).result(timeout=3)
    assert unrelated.read_bytes() == b"data"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows named mutex timeout")
def test_export_lock_timeout_keeps_original_and_cleans_temporary_file(tmp_path, monkeypatch):
    import win32event

    source = tmp_path / "source.csv"
    source.write_bytes(b"candidate")
    target = tmp_path / "shared.csv"
    target.write_bytes(b"previous")
    wait = win32event.WaitForSingleObject
    current_thread = threading.get_ident()

    def bounded_wait(handle, timeout):
        return wait(handle, timeout if threading.get_ident() == current_thread else 25)

    monkeypatch.setattr(win32event, "WaitForSingleObject", bounded_wait)
    with report_archive.report_path_lock(target, "held by test"):
        with ThreadPoolExecutor(max_workers=1) as pool:
            job = pool.submit(software_stats_service._atomic_copy_to_target, str(source), str(target))
            with pytest.raises(TimeoutError, match="正在由 DayLens 导出"):
                job.result(timeout=3)
        assert target.read_bytes() == b"previous"
        assert not list(tmp_path.glob(".shared.csv.*.tmp"))


def test_export_unrelated_permission_failure_is_preserved_and_cleans_temp(tmp_path, monkeypatch):
    source = tmp_path / "source.csv"
    source.write_bytes(b"candidate")
    target = tmp_path / "shared.csv"
    target.write_bytes(b"previous")
    original = PermissionError("injected write denial")

    def fail_replace(_temp, _destination):
        raise original

    monkeypatch.setattr(software_stats_service.os, "replace", fail_replace)
    with pytest.raises(PermissionError, match="injected write denial") as caught:
        software_stats_service._atomic_copy_to_target(str(source), str(target))
    assert caught.value is original
    assert target.read_bytes() == b"previous"
    assert not list(tmp_path.glob(".shared.csv.*.tmp"))
