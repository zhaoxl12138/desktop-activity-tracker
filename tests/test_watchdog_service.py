from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

from daylens.services import watchdog_service


HARNESS = """\
import os
import sys
import time
from pathlib import Path

from daylens.services import watchdog_service as service

service._entry_command = lambda: [sys.executable, __file__]
mode = sys.argv[1]
if mode == service.WATCHDOG_ARGUMENT:
    service.run_watchdog(int(sys.argv[2]), int(sys.argv[3]))
elif mode == 'gui':
    Path('restored').touch()
else:
    watchdog = service.Watchdog()
    watchdog.configure(True)
    pid_file = Path('pid.tmp')
    pid_file.write_text(str(watchdog.process.pid))
    pid_file.rename('watchdog_pid')
    while not Path('exit').exists():
        time.sleep(.02)
    if mode == 'disable':
        watchdog.configure(False)
        os._exit(7)
    watchdog.stop()
"""


@pytest.mark.skipif(sys.platform != "win32", reason="Windows process handles")
@pytest.mark.parametrize("mode", ["crash", "quit", "disable"])
def test_watchdog_process_lifecycle(tmp_path, mode):
    script = tmp_path / "watchdog_harness.py"
    script.write_text(HARNESS)
    source = Path(watchdog_service.__file__).resolve().parents[2]
    env = {**os.environ, "PYTHONPATH": str(source)}
    env.pop(watchdog_service.RECOVERY_ATTEMPTS_ENV, None)
    watchdog_pid = tmp_path / "watchdog_pid"

    parent = subprocess.Popen([sys.executable, str(script), mode], cwd=tmp_path, env=env)
    watchdog = None
    try:
        deadline = time.monotonic() + 8
        while not watchdog_pid.exists() and parent.poll() is None and time.monotonic() < deadline:
            time.sleep(.02)
        assert parent.poll() is None
        watchdog = psutil.Process(int(watchdog_pid.read_text()))

        if mode == "crash":
            parent.kill()
        else:
            (tmp_path / "exit").touch()
        parent.wait(timeout=8)
        watchdog.wait(timeout=8)

        restored = tmp_path / "restored"
        if mode == "crash":
            deadline = time.monotonic() + 8
            while not restored.exists() and time.monotonic() < deadline:
                time.sleep(.02)
            assert restored.exists()
        else:
            assert not restored.exists()
            assert parent.returncode == (7 if mode == "disable" else 0)
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait(timeout=8)
        if watchdog is not None and watchdog.is_running():
            watchdog.kill()
            watchdog.wait(timeout=8)


def test_recovery_retries_are_limited_to_three_in_five_minutes():
    assert watchdog_service._next_recovery_attempts("100,101,102", 103) is None
    assert watchdog_service._next_recovery_attempts("100,101,102", 400) == "101.0,102.0,400"
