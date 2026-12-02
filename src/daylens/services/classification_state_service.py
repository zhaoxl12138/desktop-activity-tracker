"""Serialized, recoverable JSON transactions for local classification decisions."""
from contextlib import closing, contextmanager
from copy import deepcopy
from functools import wraps
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
from uuid import uuid4

_LOCK = threading.RLock()
_LOCAL = threading.local()
_FILES = {'title_patterns.json', 'manual_decisions.json', 'classification_reviews.json', 'classification_operations.json'}
_JOURNAL = 'classification-transaction.json'
_COMMIT_TABLE = 'classification_state_commits'


def _raw_read(path, default):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return deepcopy(default)
    except (ValueError, UnicodeError) as exc:
        raise RuntimeError('分类状态文件损坏，已停止写入以保留原文件') from exc


def atomic_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='daylens-', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(value, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _raw_write(path, value):
    atomic_json(Path(path), value)


def _recover(directory):
    journal = directory / _JOURNAL
    value = _raw_read(journal, None)
    if value is None:
        return
    if (not isinstance(value, dict) or value.get('version') not in {1, 2}
            or not isinstance(value.get('files'), dict)
            or not set(value['files']).issubset(_FILES)
            or type(value.get('revision')) is not int):
        raise RuntimeError('分类恢复日志损坏，请保留文件并检查')
    witness = value.get('sqlite_commit')
    if value['version'] == 2 and witness is None:
        raise RuntimeError('分类恢复日志缺少提交标记')
    if witness is not None:
        if not isinstance(witness, dict):
            raise RuntimeError('无效的分类提交标记')
        name, operation = witness.get('database'), witness.get('id')
        if not isinstance(name, str) or Path(name).name != name or not isinstance(operation, str):
            raise RuntimeError('无效的分类提交标记')
        database = directory.parent / name
        if database.resolve() != database:
            raise RuntimeError('分类提交所用数据库不是原路径')
        with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as conn:
            exists = conn.execute(
                'SELECT 1 FROM sqlite_master WHERE type = ? AND name = ?',
                ('table', _COMMIT_TABLE),
            ).fetchone()
            committed = exists and conn.execute(
                f'SELECT 1 FROM {_COMMIT_TABLE} WHERE state_dir = ? AND operation = ?',
                (directory.name, operation),
            ).fetchone()
        if not committed:
            journal.unlink()
            return
    for name, payload in value['files'].items():
        _raw_write(directory / name, payload)
    _raw_write(directory / 'classification_revision.json', {'revision':value['revision']})
    journal.unlink()


@contextmanager
def state_transaction(directory, *, sqlite_commit=None):
    directory = Path(directory).resolve()
    key = str(directory)
    with _LOCK:
        active = getattr(_LOCAL, 'active', {})
        if key in active:
            if sqlite_commit is not None:
                raise RuntimeError('跨存储分类事务必须持有外层状态锁')
            yield active[key]
            return
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / 'classification.lock').open('a+b') as handle:
            handle.seek(0, os.SEEK_END)
            if not handle.tell():
                handle.write(b'0')
                handle.flush()
            deadline = time.monotonic() + 5
            while True:
                try:
                    handle.seek(0)
                    if os.name == 'nt':
                        import msvcrt
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise RuntimeError('分类状态正在保存，请稍后重试') from None
                    time.sleep(.01)
            try:
                _recover(directory)
                changes = {}
                active[key] = changes
                _LOCAL.active = active
                try:
                    yield changes
                    if changes:
                        revision = int(_raw_read(directory / 'classification_revision.json', {}).get('revision', 0)) + 1
                        journal = {'version': 1, 'revision': revision, 'files': changes}
                        if sqlite_commit is not None:
                            database, conn = sqlite_commit
                            database = Path(database).resolve(strict=True)
                            if database.parent != directory.parent:
                                raise ValueError('分类状态和数据库必须位于同一数据目录')
                            operation = uuid4().hex
                            conn.execute(
                                f'CREATE TABLE IF NOT EXISTS {_COMMIT_TABLE} '
                                '(state_dir TEXT PRIMARY KEY, operation TEXT NOT NULL)'
                            )
                            conn.execute(
                                f'INSERT OR REPLACE INTO {_COMMIT_TABLE} VALUES (?, ?)',
                                (directory.name, operation),
                            )
                            journal['version'] = 2
                            journal['sqlite_commit'] = {'database': database.name, 'id': operation}
                        _raw_write(directory / _JOURNAL, journal)
                    if sqlite_commit is not None:
                        sqlite_commit[1].commit()
                    if changes:
                        _recover(directory)
                finally:
                    active.pop(key, None)
            finally:
                handle.seek(0)
                if os.name == 'nt':
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle, fcntl.LOCK_UN)


def state_operation(function):
    @wraps(function)
    def wrapped(directory, *args, **kwargs):
        with state_transaction(directory):
            return function(directory, *args, **kwargs)
    return wrapped


def read_state(directory, name, default):
    with state_transaction(directory) as changes:
        return deepcopy(changes[name]) if name in changes else _raw_read(Path(directory) / name, default)


def write_state(directory, name, value):
    if name not in _FILES:
        raise ValueError('Unsupported classification state file')
    with state_transaction(directory) as changes:
        changes[name] = deepcopy(value)


def state_revision(directory):
    with state_transaction(directory):
        return int(_raw_read(Path(directory) / 'classification_revision.json', {}).get('revision', 0))


class ClassificationStateService:
    """One facade for mutating decisions, shared by GUI and recording tasks."""
    def __init__(self, directory):
        self.directory = Path(directory)

    @property
    def revision(self):
        return state_revision(self.directory)

    def add_hits(self, hits):
        with state_transaction(self.directory):
            patterns = read_state(self.directory, 'title_patterns.json', {})
            rows = patterns.get('patterns', []) if isinstance(patterns, dict) else []
            if isinstance(rows, list) and self._merge_hits(
                ((row.get('id'), row) for row in rows if isinstance(row, dict)), hits,
            ):
                write_state(self.directory, 'title_patterns.json', patterns)
            decisions = read_state(self.directory, 'manual_decisions.json', {})
            if isinstance(decisions, dict) and self._merge_hits(
                ((f'manual:{identity}', row) for identity, row in decisions.items()
                 if isinstance(row, dict)), hits,
            ):
                write_state(self.directory, 'manual_decisions.json', decisions)

    @staticmethod
    def _merge_hits(rows, hits):
        changed = False
        for identity, row in rows:
            hit = hits.get(identity) if isinstance(identity, str) else None
            if hit:
                row['hit_count'] = int(row.get('hit_count') or 0) + hit['count']
                row['last_used_at'] = max(str(row.get('last_used_at') or ''), hit['last_used_at'])
                changed = True
        return changed
