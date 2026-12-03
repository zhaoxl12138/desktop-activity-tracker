"""Pytest evidence collection and sandbox guards for the quality check."""

import argparse
import gc
import json
import sys
from collections import Counter
from pathlib import Path


ISOLATION_HOOK = '''
import ipaddress
import os
import sys
from pathlib import Path

root = Path(os.environ["DAYLENS_QUALITY_SANDBOX"]).resolve()


def local(host):
    if host in (None, "", "localhost", b"localhost"):
        return True
    if isinstance(host, bytes):
        host = host.decode("ascii")
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def guard(event, args):
    if event == "sqlite3.connect":
        name = os.fsdecode(args[0])
        if name in ("", ":memory:"):
            return
        if name.startswith("file:"):
            from urllib.parse import unquote, urlsplit
            parts = urlsplit(name)
            if parts.netloc:
                raise PermissionError("Quality run blocks remote SQLite files")
            name = unquote(parts.path)
            if os.name == "nt" and len(name) > 2 and name[0] == "/" and name[2] == ":":
                name = name[1:]
        if not Path(name).resolve().is_relative_to(root):
            raise PermissionError("Quality run blocks SQLite outside its sandbox")
    if event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
        address = args[-1]
        if isinstance(address, tuple) and not local(address[0]):
            raise PermissionError("Quality run blocks outbound sockets")
    if event == "socket.getaddrinfo" and not local(args[0]):
        raise PermissionError("Quality run blocks external DNS")


sys.addaudithook(guard)
if sys.platform == "win32":
    try:
        import win32cred
    except ImportError:
        pass
    else:
        def restrict(original, target_of):
            def wrapped(value, *args, **kwargs):
                if not target_of(value).startswith("DayLens/Diagnostics/"):
                    raise PermissionError("Quality run blocks real credentials")
                return original(value, *args, **kwargs)
            return wrapped

        win32cred.CredRead = restrict(win32cred.CredRead, str)
        win32cred.CredDelete = restrict(win32cred.CredDelete, str)
        win32cred.CredWrite = restrict(win32cred.CredWrite, lambda value: value["TargetName"])

os.environ["DAYLENS_QUALITY_GUARDS_ACTIVE"] = "1"
'''


class Results:
    def __init__(self):
        self.collected = []
        self.reports = {}
        self.errors = []

    def pytest_collection_finish(self, session):
        self.collected = [item.nodeid for item in session.items]

    def pytest_collectreport(self, report):
        if report.failed:
            self.errors.append(report.nodeid)

    def pytest_runtest_logreport(self, report):
        entries = self.reports.setdefault(report.nodeid, {})
        entries[report.when] = "skipped" if getattr(report, "wasxfail", None) is not None else report.outcome

    def summary(self):
        cases = {}
        for node, entries in self.reports.items():
            if entries.get("setup") == "failed" or entries.get("teardown") == "failed":
                cases[node] = "error"
            elif "skipped" in entries.values():
                cases[node] = "skipped"
            else:
                cases[node] = entries.get("call", "error")
        counts = Counter(cases.values())
        return {"collected": len(self.collected), "not_run": len(set(self.collected) - cases.keys()),
                "passed": counts["passed"], "failed": counts["failed"], "skipped": counts["skipped"],
                "errors": counts["error"], "collection_errors": self.errors, "cases": cases}


def finish_qt():
    """Join GUI workers still owned by test windows before Qt is finalized."""
    widgets = sys.modules.get("PySide6.QtWidgets")
    if widgets is None:
        return []
    app = widgets.QApplication.instance()
    if not isinstance(app, widgets.QApplication):
        return []

    from PySide6.QtCore import QCoreApplication, QEvent, QThread
    from shiboken6 import isValid

    errors = []
    module = sys.modules.get("daylens.gui.main_window")
    if module is not None:
        for window in app.topLevelWidgets():
            if not isinstance(window, module.MainWindow) or not isValid(window):
                continue
            if not module.MainWindow._suspend_dashboard_refresh(window):
                errors.append("A test MainWindow did not stop its background services")
            worker = getattr(window, "worker", None)
            if isinstance(worker, QThread) and isValid(worker) and worker.isRunning():
                if not module.stop_recording_worker_safely(worker).completed:
                    errors.append("A test MainWindow did not stop its recording worker")
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    for thread in gc.get_objects():
        if isinstance(thread, QThread) and isValid(thread) and thread != app.thread() and thread.isRunning():
            errors.append(f"Qt test thread still running: {type(thread).__name__}")
    if not errors:
        app.shutdown()
    return errors


def main():
    import os

    import pytest

    if os.environ.get("DAYLENS_QUALITY_GUARDS_ACTIVE") != "1":
        raise RuntimeError("Missing test isolation guards")
    parser = argparse.ArgumentParser()
    parser.add_argument("--coverage", action="store_true")
    parser.add_argument("--collect", action="store_true")
    parser.add_argument("--combine", action="store_true")
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("paths", nargs="*")
    args = parser.parse_args()
    if args.combine:
        import coverage

        combined = coverage.Coverage(branch=True, source=["src"], config_file=False,
                                     data_file=str(args.evidence / ".coverage"))
        combined.combine([str(path) for path in sorted(args.evidence.glob("shard-*/.coverage"))], strict=True, keep=True)
        combined.json_report(outfile=str(args.evidence / "coverage-result.json"))
        return 0
    args.evidence.mkdir(parents=True, exist_ok=True)
    results = Results()
    if args.coverage:
        import coverage

        instrumentation = coverage.Coverage(branch=True, source=["src"], config_file=False,
                                            data_file=str(args.evidence / ".coverage"))
        instrumentation.start()
    try:
        flags = ["--collect-only"] if args.collect else []
        status = pytest.main(["-q", "-ra", "--tb=short", "-p", "no:cacheprovider", *flags, *args.paths], plugins=[results])
    finally:
        summary = {**results.summary(), "node_ids": results.collected}
        result_file = args.evidence / "test-result.json"
        result_file.write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
        if args.coverage:
            instrumentation.stop()
            instrumentation.save()
    errors = finish_qt()
    if errors:
        summary["cleanup_errors"] = errors
        result_file.write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
        print("\n".join(errors), file=sys.stderr)
        return pytest.ExitCode.TESTS_FAILED
    return status


if __name__ == "__main__":
    raise SystemExit(main())
