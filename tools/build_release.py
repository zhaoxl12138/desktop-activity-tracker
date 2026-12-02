from __future__ import annotations

import os
import json
import shutil
import subprocess
import sys
import time
import platform
from datetime import datetime
from hashlib import sha256
from importlib import metadata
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
    config_dir = internal / "config"
    if sorted(path.name for path in config_dir.iterdir()) != ["config.example.yaml"]:
        raise RuntimeError("Release bundle contains an unexpected configuration file.")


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
        value = json.loads((paths.logs_dir / 'runtime-state.json').read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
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
    from daylens.runtime import resolve_config_path
    from daylens.services.backup_service import create_backup

    return create_backup(paths, resolve_config_path(), before_update=suffix)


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
    try:
        if paths is not None:
            _stop_running_gracefully(paths)
            _backup_runtime(paths, suffix)
        _publish_staging(previous)
    except Exception:
        if running and RELEASE_EXE.exists() and not _running_daylens_pids():
            _start_release()
        raise
    if not running:
        return
    try:
        candidate = _start_release()
        if not _wait_for_recording(paths, candidate):
            raise RuntimeError('新版未确认采样成功')
    except Exception:
        failed = RELEASE_STAGING_DIR.with_name('release_failed-' + suffix)
        try:
            _restore_previous_release(previous, failed, paths)
        except Exception as rollback_error:
            if not previous.exists():
                raise RuntimeError('旧程序目录已恢复，但自动启动失败，请手动启动 DayLens。') from rollback_error
            raise RuntimeError(
                f'新版未达到就绪状态，自动回滚中断。旧程序保留在 {previous}。'
                f'安全退出新版后，可执行 tools/build_release.py --recover {previous.name} 恢复。'
            ) from rollback_error
        raise


def _restore_previous_release(previous, failed, paths):
    if _running_daylens_pids():
        try:
            _stop_running_gracefully(paths if paths is not None else _active_runtime_paths())
        except (OSError, RuntimeError):
            # A candidate that exited while the request was in flight no
            # longer holds the directory. Otherwise leave it and the backup intact.
            if _running_daylens_pids():
                raise
    if RELEASE_DIR.exists():
        if failed.exists():
            raise FileExistsError(failed)
        os.replace(RELEASE_DIR, failed)
    os.replace(previous, RELEASE_DIR)
    _start_release()


def recover_release(previous_name: str) -> None:
    prefix = RELEASE_PREVIOUS_DIR.name + '-'
    suffix = previous_name.removeprefix(prefix)
    try:
        parsed = datetime.strptime(suffix, '%Y%m%d-%H%M%S-%f')
    except ValueError:
        raise ValueError('请选择自动更新保留的旧程序目录名。') from None
    if previous_name != prefix + parsed.strftime('%Y%m%d-%H%M%S-%f'):
        raise ValueError('请选择自动更新保留的旧程序目录名。')
    previous = ROOT / previous_name
    if previous.resolve() != previous.absolute() or not (previous / RELEASE_EXE.name).is_file():
        raise FileNotFoundError(previous)
    if RELEASE_DIR.resolve() != RELEASE_DIR.absolute():
        raise ValueError(f'更新目录无效: {RELEASE_DIR}')
    paths = _active_runtime_paths() if _running_daylens_pids() else None
    failed = ROOT / ('release_failed-' + suffix)
    _restore_previous_release(previous, failed, paths)


def _copy_dist_to_staging() -> None:
    _reset_directory(RELEASE_STAGING_DIR)
    for item in DIST_APP_DIR.iterdir():
        target = RELEASE_STAGING_DIR / item.name
        if item.is_dir():
            shutil.copytree(item, target, dirs_exist_ok=True)
        else:
            shutil.copy2(item, target)


def _locked_release_inputs() -> dict:
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12) or platform.machine().casefold() != "amd64":
        raise RuntimeError("正式发布需要使用 Windows x64 的 Python 3.12 环境。")
    inputs = {}
    lock = ROOT / "requirements-release-win312.txt"
    for line in lock.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        requirement, wheel_hash = line.split(" --hash=sha256:", 1)
        name, version = requirement.split("==", 1)
        try:
            distribution = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            raise RuntimeError(f"发布环境缺少 {requirement}，请从锁文件安装。") from None
        if distribution.version != version:
            raise RuntimeError(f"发布环境需要 {requirement}，当前版本为 {distribution.version}。")
        inputs[name] = (distribution, wheel_hash)
    return inputs


def _write_release_inventory(staging: Path, inputs: dict, origin_file: Path) -> None:
    """Record measured PyInstaller inputs and checksum the staged files."""
    import sqlite3
    import ssl
    import tomllib
    from PySide6.QtCore import qVersion

    origins = {Path(path).resolve() for path in json.loads(origin_file.read_text(encoding="utf-8"))}
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    packages = []
    components = []
    for name, (distribution, wheel_hash) in inputs.items():
        licenses = []
        bundled = False
        for entry in distribution.files or ():
            source = Path(distribution.locate_file(entry)).resolve()
            bundled = bundled or source in origins
            if (not entry.parts or entry.is_absolute() or ".." in entry.parts
                    or not entry.parts[0].casefold().endswith(".dist-info")):
                continue
            if "licenses" not in entry.parts and not entry.name.casefold().startswith(("license", "copying", "notice")):
                continue
            if not source.is_file():
                continue
            relative = Path("licenses") / name / Path(*entry.parts[1:])
            destination = staging / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
            licenses.append(relative.as_posix())
        packages.append({
            "name": name, "version": distribution.version, "license_files": sorted(licenses),
            "license_expression": distribution.metadata.get("License-Expression"),
            "locked_wheel_sha256": wheel_hash, "present_in_analysis": bundled,
        })
        if bundled:
            pypi_name = name.casefold().replace("_", "-")
            components.append({
                "type": "library", "name": name, "version": distribution.version,
                "purl": f"pkg:pypi/{pypi_name}@{distribution.version}",
            })
    components.extend((
        {"type": "framework", "name": "CPython", "version": platform.python_version()},
        {"type": "library", "name": "Qt", "version": qVersion()},
        {"type": "library", "name": "SQLite", "version": sqlite3.sqlite_version},
        {"type": "library", "name": "OpenSSL", "version": ssl.OPENSSL_VERSION.split()[1]},
    ))
    (staging / "bom.cdx.json").write_text(json.dumps({
        "bomFormat": "CycloneDX", "specVersion": "1.6", "version": 1,
        "metadata": {"component": {"type": "application", "name": "DayLens", "version": version}},
        "components": components,
    }, indent=2) + "\n", encoding="utf-8")
    checksums = {}
    for path in sorted(staging.rglob("*")):
        if path.is_file():
            digest = sha256()
            with path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
            checksums[path.relative_to(staging).as_posix()] = digest.hexdigest()
    (staging / "release-inventory.json").write_text(json.dumps({
        "version": 1, "python": sys.version.split()[0], "build_inputs": packages,
        "files_sha256": checksums,
    }, indent=2) + "\n", encoding="utf-8")


def _reset_directory(path: Path) -> None:
    if path.parent.resolve() != ROOT.resolve() or path.resolve() != path.absolute():
        raise ValueError(f"Invalid build directory: {path}")
    _remove_directory(path, required=True)
    path.mkdir()


def build_release(*, publish: bool = True) -> None:
    inputs = _locked_release_inputs()
    _reset_directory(BUILD_TEMP_DIR)
    _reset_directory(DIST_DIR)
    origin_file = BUILD_TEMP_DIR / "component-origins.json"
    environment = _sanitized_build_environment()
    environment["DAYLENS_BUILD_ORIGINS"] = str(origin_file)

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
        env=environment,
    )

    if not DIST_APP_DIR.exists():
        raise FileNotFoundError(f"Missing bundled app directory: {DIST_APP_DIR}")

    if not (DIST_APP_DIR / "DayLens.exe").exists():
        raise FileNotFoundError(f"Missing bundled executable: {DIST_APP_DIR / 'DayLens.exe'}")

    _validate_dist_runtime()

    _copy_dist_to_staging()
    _write_release_inventory(RELEASE_STAGING_DIR, inputs, origin_file)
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
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--stage-only', action='store_true',
                      help='Build and validate without stopping or replacing the running release')
    mode.add_argument('--recover', metavar='PREVIOUS_DIRECTORY',
                      help='Recover an earlier installation from an interrupted update')
    args = parser.parse_args()
    if args.recover:
        recover_release(args.recover)
    else:
        build_release(publish=not args.stage_only)
