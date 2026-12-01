"""Windows process supervision for the DayLens GUI."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from pathlib import Path


WATCHDOG_ARGUMENT = "--daylens-watchdog"
RECOVERY_ATTEMPTS_ENV = "DAYLENS_WATCHDOG_RECOVERY_ATTEMPTS"
RECOVERY_WINDOW_SECONDS = 300
MAX_RECOVERY_ATTEMPTS = 3
LOGGER = logging.getLogger(__name__)


def _entry_command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, str(Path(__file__).resolve().parents[1] / "main.py")]


def _spawn(arguments: list[str], *, env: dict[str, str], **kwargs) -> subprocess.Popen:
    if getattr(sys, "frozen", False):
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return subprocess.Popen(
        [*_entry_command(), *arguments],
        close_fds=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
        env=env,
        **kwargs,
    )


class Watchdog:
    def __init__(self, recovery_attempts: str = ""):
        self.recovery_attempts = recovery_attempts
        self.process: subprocess.Popen | None = None
        self.stop_event = None

    def configure(self, enabled: bool) -> None:
        if not enabled:
            self.stop()
            return
        if self.process is not None and self.process.poll() is None:
            return
        self.stop()
        from pywintypes import error as Win32Error

        try:
            self._start()
        except (OSError, Win32Error):
            LOGGER.exception("Unable to start the DayLens watchdog")

    def _start(self) -> None:
        import win32api
        import win32con
        import win32event

        # Inherit two handles so the watcher never has to find the parent by PID.
        # A process handle remains valid if the parent dies during watcher startup.
        stop_event = win32event.CreateEvent(None, True, False, None)
        try:
            parent = win32api.OpenProcess(win32con.SYNCHRONIZE, True, os.getpid())
            try:
                os.set_handle_inheritable(int(stop_event), True)
                try:
                    startup = subprocess.STARTUPINFO(
                        lpAttributeList={"handle_list": [int(parent), int(stop_event)]}
                    )
                    self.process = _spawn(
                        [WATCHDOG_ARGUMENT, str(int(parent)), str(int(stop_event))],
                        env={**os.environ, RECOVERY_ATTEMPTS_ENV: self.recovery_attempts},
                        startupinfo=startup,
                    )
                finally:
                    os.set_handle_inheritable(int(stop_event), False)
            finally:
                parent.Close()
        except BaseException:
            stop_event.Close()
            raise
        self.stop_event = stop_event

    def stop(self) -> None:
        if self.stop_event is None or self.process is None:
            return
        import win32event

        try:
            win32event.SetEvent(self.stop_event)
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            self.process.wait()
        finally:
            self.stop_event.Close()
            self.stop_event = None
            self.process = None


def _next_recovery_attempts(previous: str, now: float) -> str | None:
    try:
        times = [float(value) for value in previous.split(",")] if previous else []
    except ValueError:
        times = []
    recent = [attempt for attempt in times if 0 <= now - attempt < RECOVERY_WINDOW_SECONDS]
    if len(recent) >= MAX_RECOVERY_ATTEMPTS:
        return None
    return ",".join(map(str, [*recent, now]))


def run_watchdog(parent_handle: int, stop_handle: int) -> None:
    import win32event

    # If both handles are signalled, explicit shutdown wins.
    result = win32event.WaitForMultipleObjects(
        [stop_handle, parent_handle], False, win32event.INFINITE
    )
    if result != win32event.WAIT_OBJECT_0 + 1:
        return

    previous = os.environ.get(RECOVERY_ATTEMPTS_ENV, "")
    attempts = _next_recovery_attempts(previous, time.monotonic())
    if attempts is not None:
        _spawn(["gui"], env={**os.environ, RECOVERY_ATTEMPTS_ENV: attempts})
