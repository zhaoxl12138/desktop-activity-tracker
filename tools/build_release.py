from __future__ import annotations

import os
import json
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DIST_DIR = ROOT / "dist"
BUILD_TEMP_DIR = ROOT / "build_temp"
RELEASE_DIR = ROOT / "release"
RELEASE_STAGING_DIR = ROOT / "release_staging"
RELEASE_PREVIOUS_DIR = ROOT / "release_previous"
SPEC_PATH = ROOT / "DayLens.spec"
DIST_APP_DIR = DIST_DIR / "DayLens"
RELEASE_EXE = RELEASE_DIR / "DayLens.exe"
_QT_SMOKE_ENV = "DAYLENS_QT_SMOKE"


def _sanitized_build_environment(source: dict[str, str] | None = None) -> dict[str, str]:
    """Remove host-agent dependency directories from the PyInstaller PATH."""
    env = dict(os.environ if source is None else source)
    path_entries = env.get("PATH", "").split(os.pathsep)
    env["PATH"] = os.pathsep.join(
        entry
        for entry in path_entries
        if "codex-runtimes" not in entry.casefold()
    )
    return env


def _validate_dist_runtime() -> None:
    """Reject app-local Windows UCRT/API-set DLLs that can shadow the OS."""
    internal = DIST_APP_DIR / "_internal"
    contaminated = sorted(
        path.name
        for path in internal.glob("*.dll")
        if path.name.casefold() == "ucrtbase.dll"
        or path.name.casefold().startswith("api-ms-win-")
    )
    if contaminated:
        raise RuntimeError(
            "Contaminated Windows runtime DLLs in bundle: "
            + ", ".join(contaminated)
        )


def _running_daylens_pids():
    import psutil
    target = os.path.normcase(str(RELEASE_EXE.resolve()))
    return [p.pid for p in psutil.process_iter(['exe'])
            if os.path.normcase(p.info.get('exe') or '') == target]


def _active_runtime_paths():
    sys.path.insert(0, str(ROOT / 'src'))
    from daylens import database
    from daylens.app_paths import AppPaths
    from daylens.runtime import load_config, resolve_config_path

    return AppPaths.from_database(database.get_db_path(load_config(resolve_config_path())))


def _read_runtime_state(paths):
    try:
        return json.loads((paths.logs_dir / 'runtime-state.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def _stop_running_gracefully(paths) -> None:
    """Abort publication unless the application confirms its own safe exit."""
    if not _running_daylens_pids():
        return
    if _read_runtime_state(paths).get('pid') not in _running_daylens_pids():
        raise RuntimeError('无法确认当前安装的记录进程，已取消更新')
    from daylens.services.maintenance_control import request_exit_and_wait
    request_exit_and_wait(paths.database.parent)
    deadline = time.monotonic()+5
    while _running_daylens_pids() and time.monotonic()<deadline:
        time.sleep(.1)
    if _running_daylens_pids():
        raise RuntimeError('DayLens未安全退出，发布已停止')
    if _read_runtime_state(paths).get('status') != 'clean':
        raise RuntimeError('DayLens未确认安全保存，发布已停止')


def _smoke_test(exe_path: Path) -> None:
    """Import Qt and initialize its platform plugin in the bundled runtime."""
    env = dict(os.environ)
    env[_QT_SMOKE_ENV] = "1"
    subprocess.run(
        [str(exe_path)],
        cwd=exe_path.parent,
        capture_output=True,
        timeout=20,
        check=True,
        env=env,
    )
    env.pop(_QT_SMOKE_ENV, None)
    env['DAYLENS_CREDENTIAL_SMOKE'] = '1'
    subprocess.run(
        [str(exe_path)], cwd=exe_path.parent, capture_output=True,
        timeout=20, check=True, env=env,
    )


def _remove_directory(path: Path, *, required: bool) -> bool:
    for _ in range(8):
        if not path.exists():
            return True
        try:
            shutil.rmtree(path)
            return True
        except OSError:
            time.sleep(0.5)
    if required:
        raise OSError(f"Unable to remove release directory: {path}")
    print(f"[WARN] Old rollback directory retained: {path}")
    return False


def _publish_staging(previous=None) -> None:
    """Atomically swap the prepared release, retaining the old version for rollback."""
    previous = previous or RELEASE_PREVIOUS_DIR
    if previous.exists():
        raise RuntimeError('Previous release exists; archive it before publishing')
    if RELEASE_DIR.exists():
        os.replace(RELEASE_DIR, previous)
    try:
        os.replace(RELEASE_STAGING_DIR, RELEASE_DIR)
    except Exception:
        if previous.exists() and not RELEASE_DIR.exists():
            os.replace(previous, RELEASE_DIR)
        raise
    # Retain the previous program until a separate explicit cleanup operation.


def _backup_runtime(paths, suffix):
    from daylens import get_data_dir
    from daylens.services.recording_preference import RECORDING_PREFERENCE_FILE

    backup = paths.database.parent / 'backups' / ('before-update-' + suffix)
    backup.mkdir(parents=True)
    if paths.database.is_file():
        with closing(sqlite3.connect(paths.database.as_uri() + '?mode=ro', uri=True)) as source:
            with closing(sqlite3.connect(backup / 'usage.db')) as destination:
                source.backup(destination)
    for path in (paths.recovery_file, paths.reports_dir, paths.phone_archive,
                 paths.intelligence_dir, paths.database.parent / 'user_config.yaml',
                 Path(get_data_dir()) / RECORDING_PREFERENCE_FILE,
                 ROOT / 'data' / 'user_config.yaml', ROOT / 'config' / 'config.yaml'):
        if not path.exists():
            continue
        destination = backup / path.name
        if destination.exists():
            continue
        if path.is_dir():
            shutil.copytree(path, destination)
        else:
            shutil.copy2(path, destination)


def _start_release():
    return subprocess.Popen([str(RELEASE_EXE)], cwd=RELEASE_DIR,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=subprocess.DETACHED_PROCESS)


def _wait_for_recording(paths, process, timeout=30):
    deadline = time.monotonic() + timeout
    while process.poll() is None and time.monotonic() < deadline:
        state = _read_runtime_state(paths)
        if (state.get('pid') == process.pid and state.get('status') == 'running'
                and state.get('phase') in {'recording_ready', 'recording_paused'}):
            return True
        time.sleep(.2)
    return False


def _deploy_staging():
    suffix = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    previous = RELEASE_PREVIOUS_DIR.with_name(RELEASE_PREVIOUS_DIR.name + '-' + suffix)
    if not (RELEASE_STAGING_DIR / RELEASE_EXE.name).is_file() or previous.exists():
        raise RuntimeError('无法准备更新目录')
    for path in (RELEASE_DIR, RELEASE_STAGING_DIR, previous):
        if path.parent.resolve() != ROOT.resolve() or path.resolve() != path.absolute():
            raise RuntimeError(f'更新目录无效: {path}')
    running = bool(_running_daylens_pids())
    paths = _active_runtime_paths() if running else None
    if paths is not None:
        _backup_runtime(paths, suffix)
        _stop_running_gracefully(paths)
    try:
        _publish_staging(previous)
    except Exception:
        if running and RELEASE_EXE.exists():
            _start_release()
        raise
    if not running:
        return
    try:
        candidate = _start_release()
        if not _wait_for_recording(paths, candidate):
            raise RuntimeError('新版未确认采样成功')
    except Exception:
        if _running_daylens_pids():
            _stop_running_gracefully(paths)
        failed = RELEASE_STAGING_DIR.with_name('release_failed-' + suffix)
        os.replace(RELEASE_DIR, failed)
        os.replace(previous, RELEASE_DIR)
        _start_release()
        raise


def _copy_dist_to_staging() -> None:
    _reset_directory(RELEASE_STAGING_DIR)
    for item in DIST_APP_DIR.iterdir():
        target = RELEASE_STAGING_DIR / item.name
        if item.is_dir():
            shutil.copytree(item, target, dirs_exist_ok=True)
        else:
            shutil.copy2(item, target)


def _reset_directory(path: Path) -> None:
    if path.exists():
        for _ in range(5):
            time.sleep(0.5)
            try:
                shutil.rmtree(path)
                break
            except OSError:
                time.sleep(0.5)
    path.mkdir(parents=True, exist_ok=True)


def build_release(*, publish: bool = True) -> None:
    _reset_directory(BUILD_TEMP_DIR)
    _reset_directory(DIST_DIR)

    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            str(SPEC_PATH),
            "--noconfirm",
            "--distpath",
            str(DIST_DIR),
            "--workpath",
            str(BUILD_TEMP_DIR),
        ],
        cwd=ROOT,
        check=True,
        env=_sanitized_build_environment(),
    )

    if not DIST_APP_DIR.exists():
        raise FileNotFoundError(f"Missing bundled app directory: {DIST_APP_DIR}")

    if not (DIST_APP_DIR / "DayLens.exe").exists():
        raise FileNotFoundError(f"Missing bundled executable: {DIST_APP_DIR / 'DayLens.exe'}")

    _validate_dist_runtime()

    _copy_dist_to_staging()
    staging_exe = RELEASE_STAGING_DIR / "DayLens.exe"
    _smoke_test(staging_exe)
    if not publish:
        print(f"Validated staging release prepared at: {RELEASE_STAGING_DIR}")
        return
    _deploy_staging()

    _create_desktop_shortcut(str(RELEASE_DIR / "DayLens.exe"))
    print(f"Release prepared at: {RELEASE_DIR}")


def _create_desktop_shortcut(exe_path: str) -> None:
    """Create (or refresh) a desktop shortcut for DayLens."""
    import os

    try:
        from win32com.client import Dispatch
    except ImportError:
        return

    desktop = os.path.join(os.environ.get("USERPROFILE", ""), "Desktop")
    if not os.path.isdir(desktop):
        return

    shell = Dispatch("WScript.Shell")
    shortcut = shell.CreateShortcut(os.path.join(desktop, "DayLens.lnk"))
    shortcut.TargetPath = exe_path
    shortcut.WorkingDirectory = os.path.dirname(exe_path)
    shortcut.Description = "DayLens"
    shortcut.Save()
    print(f"Desktop shortcut created: {desktop}\\DayLens.lnk")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--stage-only', action='store_true',
                        help='Build and validate without stopping or replacing the running release')
    args = parser.parse_args()
    build_release(publish=not args.stage_only)
