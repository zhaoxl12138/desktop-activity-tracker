"""Settings-related persistence and OS integration helpers."""

from __future__ import annotations

import os
import copy
import json
from pathlib import Path
from datetime import datetime, timedelta

import yaml

from .. import database, get_app_root, get_data_dir
from ..runtime import resolve_release_exe_path
from ..utils import load_user_config, save_user_config


def normalize_database_path(path: str) -> str:
    """Return the effective absolute database path for this installation."""
    expanded = os.path.expandvars(os.path.expanduser(path.strip()))
    if not expanded:
        raise ValueError("数据库路径不能为空")
    if not os.path.isabs(expanded):
        expanded = database.get_db_path({"db_path": expanded})
    return os.path.abspath(expanded)


def load_page_config(config_path: str, db_path: str) -> dict:
    try:
        with open(config_path, "r", encoding="utf-8") as handle:
            config = yaml.safe_load(handle) or {}
    except (FileNotFoundError, yaml.YAMLError):
        config = {}

    if not isinstance(config, dict):
        config = {}

    user_config = load_user_config()
    if isinstance(user_config, dict):
        for key in ("obsidian_output_path", "theme", "db_path", "secondary_backup_dir"):
            if key in user_config and user_config[key]:
                config[key] = user_config[key]

    configured_db_path = config.get("db_path", db_path)
    effective_db_path = normalize_database_path(
        configured_db_path if isinstance(configured_db_path, str) else db_path
    )
    config["db_path"] = effective_db_path
    database.merge_db_settings(config, effective_db_path)
    config.pop("show_home_poetry", None)
    return config


def preflight_database_selection(current_path: str, selected_path: str) -> None:
    from .bootstrap_runtime_service import resolve_runtime_paths
    from .restart_service import database_path_changed
    from .session_recovery_service import SessionRecoverySpool

    if not database_path_changed(current_path, selected_path):
        return
    paths = resolve_runtime_paths({"db_path": selected_path})
    if paths.database.is_dir():
        raise ValueError("请选择数据库文件。")
    if paths.database.exists():
        database.validate_database_file(paths.database)
    SessionRecoverySpool(paths.database, recovery_path=paths.recovery_file).load_sessions()
    parent = next(path for path in paths.database.parents if path.exists())
    if not parent.is_dir():
        raise ValueError("数据库目录不可用。")


def _database_switch_file() -> Path:
    return Path(get_data_dir()) / "database-switch.json"


def commit_database_switch(current: str, selected: str) -> None:
    from .intelligence_state import atomic_json

    preflight_database_selection(current, selected)
    atomic_json(_database_switch_file(), {"version": 1, "previous": current, "selected": selected})
    save_user_config({"db_path": selected})


def finish_database_switch(active: str, *, rollback: bool = False) -> bool:
    from .restart_service import database_path_changed

    marker = _database_switch_file()
    try:
        state = json.loads(marker.read_text(encoding="utf-8"))
        if state.get("version") != 1 or database_path_changed(active, state["selected"]):
            return False
        previous = state["previous"]
        if not isinstance(previous, str) or not os.path.isabs(previous):
            return False
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return False
    if rollback:
        save_user_config({"db_path": previous})
    marker.unlink(missing_ok=True)
    return True


def save_page_config(
    *,
    config_path: str,
    db_path: str,
    config: dict,
    sample_interval: int,
    idle_threshold: int,
    startup_enabled: bool,
    new_db_path: str,
    obsidian_output_path: str,
    secondary_backup_dir: str | None = None,
    watchdog_enabled: bool | None = None,
    defer_database_switch: bool = False,
    weekday_entertainment_limit_minutes: int = 60,
    weekend_entertainment_limit_minutes: int = 120,
) -> dict:
    normalized_db_path = normalize_database_path(new_db_path)

    updated = copy.deepcopy(config)
    updated.pop("show_home_poetry", None)
    updated["sample_interval_seconds"] = sample_interval
    updated["idle_threshold_seconds"] = idle_threshold
    updated["db_path"] = normalized_db_path
    updated["startup_enabled"] = startup_enabled
    if watchdog_enabled is not None:
        updated["watchdog_enabled"] = watchdog_enabled
    updated["obsidian_output_path"] = obsidian_output_path
    if secondary_backup_dir is not None:
        if secondary_backup_dir and not Path(secondary_backup_dir).is_absolute():
            raise ValueError("请输入第二备份位置的完整路径，或留空关闭。")
        updated["secondary_backup_dir"] = secondary_backup_dir
    updated["theme"] = updated.get("theme", "dark")
    updated["weekday_entertainment_limit_minutes"] = max(
        0, min(720, int(weekday_entertainment_limit_minutes))
    )
    updated["weekend_entertainment_limit_minutes"] = max(
        0, min(720, int(weekend_entertainment_limit_minutes))
    )

    tracker = updated.setdefault("tracker", {})
    tracker["sample_interval_seconds"] = sample_interval
    tracker["idle_threshold_seconds"] = idle_threshold

    effective_db_path = db_path if defer_database_switch else normalized_db_path
    if defer_database_switch:
        updated["db_path"] = db_path
    connection = database.init_db(effective_db_path)
    database.close_db(connection)

    database.save_settings(effective_db_path, updated)
    persisted = {
        key: updated[key]
        for key in ("obsidian_output_path", "theme", "db_path", "secondary_backup_dir")
        if key in updated and updated[key]
    }
    remove_keys = {"obsidian_output_path"} if not obsidian_output_path else set()
    if secondary_backup_dir == "":
        remove_keys.add("secondary_backup_dir")
    save_user_config(persisted, remove_keys=remove_keys)
    return updated


def get_startup_link_path() -> str:
    startup_dir = os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup")
    return os.path.join(startup_dir, "DayLens.lnk")


def get_release_exe_path() -> str:
    return resolve_release_exe_path(get_app_root())


def toggle_startup_shortcut(enable: bool, exe_path: str, link_path: str | None = None) -> None:
    link_path = link_path or get_startup_link_path()
    if enable:
        if not os.path.isfile(exe_path):
            raise FileNotFoundError(exe_path)
        import win32com.client

        shell = win32com.client.Dispatch("WScript.Shell")
        shortcut = shell.CreateShortcut(link_path)
        shortcut.TargetPath = exe_path
        shortcut.WorkingDirectory = os.path.dirname(exe_path)
        shortcut.Description = "DayLens - 个人数字行为分析系统"
        shortcut.WindowStyle = 7
        shortcut.Save()
        return

    try:
        os.remove(link_path)
    except OSError:
        pass


def preview_old_logs(db_path: str, days: int = 30) -> tuple[str, int, int]:
    cutoff = (
        datetime.now().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days)
    ).strftime("%Y-%m-%d")
    covered, retained = database.delete_activity_logs_before(db_path, cutoff, preview=True)
    return cutoff, covered, retained


def cleanup_old_logs(db_path: str, *, cutoff: str) -> tuple[int, int]:
    return database.delete_activity_logs_before(db_path, cutoff)
