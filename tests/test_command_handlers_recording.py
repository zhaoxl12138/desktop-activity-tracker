import signal
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from daylens.services import command_handlers


class FakeRecordingLock:
    def close(self):
        pass


@pytest.fixture(autouse=True)
def isolate_recording_lock(monkeypatch):
    fake_lock = FakeRecordingLock()
    monkeypatch.setattr(
        command_handlers,
        "acquire_recording_lock",
        lambda: (True, fake_lock),
    )
    return fake_lock


def test_cli_shutdown_persists_short_tail_via_tracker_protocol(monkeypatch):
    tail = SimpleNamespace(duration_seconds=1, switch_reason="")
    persisted = []
    rewritten = []
    finish_reasons = []
    signal_handlers = {}
    startup_order = []

    class FakeStore:
        def __init__(self, _db_path):
            self.closed = False

        def persist_session(self, session):
            persisted.append(session)
            return 1

        def rewrite_session(self, session):
            rewritten.append(session)
            return 1

        def close(self):
            self.closed = True

    class FakeTracker:
        def __init__(
            self,
            *,
            on_session_end,
            on_session_rewrite,
            **_kwargs,
        ):
            startup_order.append("tracker")
            self.on_session_end = on_session_end
            self.on_session_rewrite = on_session_rewrite
            self.current_session = tail

        def tick(self, _idle_seconds, _window):
            self.on_session_rewrite(self.current_session)
            return None

        def finish_current(self, reason):
            finish_reasons.append(reason)
            self.current_session.switch_reason = reason
            result = self.on_session_end(self.current_session)
            self.current_session = None
            return result

    class FakeSpool:
        path = "usage.db.session-recovery.json"

        def __init__(self, _db_path):
            pass

        def replay(self, _store):
            startup_order.append("replay")
            return 0

        def store_sessions(self, _sessions):
            raise AssertionError("shutdown should persist directly")

    store_holder = {}

    def create_store(db_path):
        store = FakeStore(db_path)
        store_holder["store"] = store
        return store

    monkeypatch.setattr(
        command_handlers.database,
        "get_db_path",
        lambda _config: "usage.db",
    )
    monkeypatch.setattr(
        command_handlers,
        "Classifier",
        lambda *_args: object(),
    )
    monkeypatch.setattr(command_handlers, "SessionRuntimeStore", create_store)
    monkeypatch.setattr(command_handlers, "SessionRecoverySpool", FakeSpool)
    monkeypatch.setattr(command_handlers, "SessionTracker", FakeTracker)
    monkeypatch.setattr(
        command_handlers,
        "get_idle_seconds",
        lambda: startup_order.append("sample") or 0,
    )
    monkeypatch.setattr(
        command_handlers,
        "get_foreground_window_info",
        lambda: None,
    )
    monkeypatch.setattr(
        command_handlers.signal,
        "signal",
        lambda sig, handler: signal_handlers.__setitem__(sig, handler),
    )
    monkeypatch.setattr(
        command_handlers.time,
        "sleep",
        lambda _seconds: signal_handlers[signal.SIGINT](signal.SIGINT, None),
    )

    command_handlers.handle_start(
        {
            "tracker": {
                "sample_interval_seconds": 1,
                "flush_interval_seconds": 5,
                "idle_threshold_seconds": 60,
                "min_session_seconds": 2,
            }
        },
        "config.yaml",
    )

    assert finish_reasons == ["shutdown"]
    assert startup_order[:3] == ["replay", "tracker", "sample"]
    assert persisted == [tail]
    assert rewritten == [tail]
    assert tail.switch_reason == "shutdown"
    assert store_holder["store"].closed is True


def _run_cli_with_finish_results(
    monkeypatch,
    finish_results,
    *,
    pending_rewrites=(),
):
    signal_handlers = {}
    finish_reasons = []
    results = iter(finish_results)

    class FakeStore:
        def __init__(self, _db_path):
            self.closed = False

        def persist_session(self, _session):
            return 1

        def rewrite_session(self, session):
            return self.persist_session(session)

        def close(self):
            self.closed = True

    class FakeTracker:
        def __init__(self, **_kwargs):
            self._pending_rewrites = list(pending_rewrites)
            self.current_session = SimpleNamespace(
                session_id="cli-tail",
                duration_seconds=1,
            )

        def tick(self, _idle_seconds, _window):
            return None

        def finish_current(self, reason):
            finish_reasons.append(reason)
            result = next(results)
            if isinstance(result, BaseException):
                raise result
            if result:
                self.current_session = None
            return result

        def pending_rewrite_sessions(self):
            return tuple(self._pending_rewrites)

        def drain_pending_rewrites(self):
            return not self._pending_rewrites

        def acknowledge_pending_rewrites(self, session_ids):
            acknowledged = {str(session_id) for session_id in session_ids}
            self._pending_rewrites = [
                session
                for session in self._pending_rewrites
                if session.session_id not in acknowledged
            ]

    store_holder = {}

    def create_store(db_path):
        store = FakeStore(db_path)
        store_holder["store"] = store
        return store

    monkeypatch.setattr(
        command_handlers.database,
        "get_db_path",
        lambda _config: "usage.db",
    )
    monkeypatch.setattr(command_handlers, "Classifier", lambda *_args: object())
    monkeypatch.setattr(command_handlers, "SessionRuntimeStore", create_store)
    monkeypatch.setattr(command_handlers, "SessionTracker", FakeTracker)
    monkeypatch.setattr(command_handlers, "get_idle_seconds", lambda: 0)
    monkeypatch.setattr(
        command_handlers,
        "get_foreground_window_info",
        lambda: None,
    )
    monkeypatch.setattr(
        command_handlers.signal,
        "signal",
        lambda sig, handler: signal_handlers.__setitem__(sig, handler),
    )
    monkeypatch.setattr(
        command_handlers.time,
        "sleep",
        lambda _seconds: signal_handlers[signal.SIGINT](signal.SIGINT, None),
    )
    config = {
        "tracker": {
            "sample_interval_seconds": 1,
            "flush_interval_seconds": 5,
            "idle_threshold_seconds": 60,
            "min_session_seconds": 2,
            "persistence_shutdown_retry_attempts": 3,
        }
    }

    return (
        lambda: command_handlers.handle_start(config, "config.yaml"),
        finish_reasons,
        store_holder,
    )


def test_cli_shutdown_retries_false_finish_until_success(monkeypatch, capsys):
    run, finish_reasons, store_holder = _run_cli_with_finish_results(
        monkeypatch,
        [False, True],
    )

    run()

    assert finish_reasons == ["shutdown", "shutdown"]
    assert store_holder["store"].closed is True
    assert "数据库已安全关闭" in capsys.readouterr().out


def test_cli_shutdown_persistent_failure_spools_then_closes(monkeypatch, capsys):
    rewrite = SimpleNamespace(session_id="cli-rewrite")
    run, finish_reasons, store_holder = _run_cli_with_finish_results(
        monkeypatch,
        [OSError("database busy"), False, False],
        pending_rewrites=[rewrite],
    )
    spooled = []

    class FakeSpool:
        path = "usage.db.session-recovery.json"

        def __init__(self, _db_path):
            pass

        def replay(self, _store):
            return 0

        def store_sessions(self, sessions):
            spooled.extend(sessions)
            return len(spooled)

    monkeypatch.setattr(command_handlers, "SessionRecoverySpool", FakeSpool)

    with pytest.raises(RuntimeError, match="session-recovery.json"):
        run()

    assert finish_reasons == ["shutdown", "shutdown", "shutdown"]
    assert [session.session_id for session in spooled] == [
        "cli-rewrite",
        "cli-tail",
    ]
    assert store_holder["store"].closed is True
    output = capsys.readouterr()
    assert "session-recovery.json" in output.err
    assert "数据库已安全关闭" not in output.out


def test_cli_sampling_sleeps_after_errors_instead_of_hot_loop(monkeypatch):
    signal_handlers = {}
    idle_calls = []
    sleep_calls = []
    now = [0.0]

    class FakeStore:
        def __init__(self, _db_path):
            pass

        def persist_session(self, _session):
            return 1

        def rewrite_session(self, session):
            return self.persist_session(session)

        def close(self):
            pass

    class FakeTracker:
        def __init__(self, **_kwargs):
            pass

        def tick(self, _idle_seconds, _window):
            return None

        def finish_current(self, _reason):
            return True

    def get_idle_seconds():
        now[0] += 0.25
        idle_calls.append(True)
        if len(idle_calls) == 1:
            raise OSError("sampling failed")
        if len(idle_calls) == 3:
            signal_handlers[signal.SIGINT](signal.SIGINT, None)
        return 0

    def sleep(seconds):
        sleep_calls.append(seconds)
        now[0] += seconds
        if len(sleep_calls) == 2:
            signal_handlers[signal.SIGINT](signal.SIGINT, None)

    monkeypatch.setattr(
        command_handlers.database,
        "get_db_path",
        lambda _config: "usage.db",
    )
    monkeypatch.setattr(command_handlers, "Classifier", lambda *_args: object())
    monkeypatch.setattr(command_handlers, "SessionRuntimeStore", FakeStore)
    monkeypatch.setattr(command_handlers, "SessionTracker", FakeTracker)
    monkeypatch.setattr(command_handlers, "get_idle_seconds", get_idle_seconds)
    monkeypatch.setattr(
        command_handlers,
        "get_foreground_window_info",
        lambda: None,
    )
    monkeypatch.setattr(
        command_handlers.signal,
        "signal",
        lambda sig, handler: signal_handlers.__setitem__(sig, handler),
    )
    monkeypatch.setattr(command_handlers.time, "sleep", sleep)
    monkeypatch.setattr(command_handlers.time, "monotonic", lambda: now[0])

    command_handlers.handle_start(
        {"tracker": {"sample_interval_seconds": 2}},
        "config.yaml",
    )

    assert len(idle_calls) == 2
    assert sleep_calls == [1.75, 1.75]


def test_cli_sustained_sampling_overruns_still_produce_trusted_time(tmp_path, monkeypatch):
    from daylens import session_tracker

    db_path = str(tmp_path / "usage.db")
    wall_origin = datetime(2026, 12, 1, 9)
    elapsed = [0.0]
    samples = [0]
    handlers = {}

    class Clock:
        @staticmethod
        def now():
            return wall_origin + timedelta(seconds=elapsed[0])

    class Classifier:
        classification_version = "rules-0123456789ab"

        def classify(self, _process, _title):
            return {
                "category_key": "coding", "category_name": "Coding",
                "active_rule": "interactive_required",
            }

    def get_idle_seconds():
        elapsed[0] += 1.125
        samples[0] += 1
        if samples[0] == 3201:
            handlers[signal.SIGINT](signal.SIGINT, None)
        return 0

    def sleep(seconds):
        elapsed[0] += seconds

    monkeypatch.setattr(session_tracker, "datetime", Clock)
    monkeypatch.setattr(session_tracker, "_get_cursor_pos", lambda: (samples[0], 0))
    monkeypatch.setattr(session_tracker, "_get_keyboard_snapshot", lambda: bytes(256))
    monkeypatch.setattr(command_handlers.time, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(command_handlers.time, "sleep", sleep)
    monkeypatch.setattr(command_handlers.signal, "signal", handlers.__setitem__)
    monkeypatch.setattr(command_handlers.database, "get_db_path", lambda _: db_path)
    monkeypatch.setattr(command_handlers, "Classifier", lambda *_args: Classifier())
    monkeypatch.setattr(command_handlers, "get_idle_seconds", get_idle_seconds)
    monkeypatch.setattr(command_handlers, "get_foreground_window_info", lambda: {
        "process_name": "Code.exe", "window_title": "main.py", "pid": 1,
    })

    command_handlers.handle_start({"tracker": {"sample_interval_seconds": 1}}, "config.yaml")

    totals = command_handlers.database.query_date_stats(db_path, "2026-12-01")["totals"]
    assert totals["anomaly_count"] == 0
    assert totals["engaged_seconds"] == 3601
