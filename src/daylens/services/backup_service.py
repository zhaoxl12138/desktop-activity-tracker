"""Portable snapshots of a DayLens data directory."""

from __future__ import annotations

from hashlib import sha256
import json
import os
import shutil
import stat
import tempfile
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from uuid import uuid4

import yaml

from .. import database, get_data_dir
from ..app_paths import AppPaths
from ..utils import _atomic_write_user_config, _validated_user_config
from .classification_state_service import atomic_json, state_transaction
from .recording_preference import RECORDING_PREFERENCE_FILE


DAILY_BACKUP_JOB = "backup:daily"
MANUAL_BACKUP_JOB = "backup:manual"
RESTORE_BACKUP_JOB = "backup:restore"
_DATABASE_NAME = "usage.db"
_RECOVERY_NAME = "usage.db.session-recovery.json"
_PORTABLE_DIRECTORIES = ("reports", "iphone-screen-time", "intelligence")
_PORTABLE_FILES = ("config.yaml", "user_config.yaml", _RECOVERY_NAME, RECORDING_PREFERENCE_FILE)
SECONDARY_BACKUP_FOLDER = "DayLens-backups"


@dataclass(frozen=True)
class BackupResult:
    primary: Path
    secondary: Path | None = None
    secondary_error: str = ""


def _is_link(path: Path) -> bool:
    info = path.lstat()
    return path.is_symlink() or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def _copy_path(source: Path, destination: Path) -> None:
    try:
        if _is_link(source):
            return
        if not source.is_dir():
            shutil.copy2(source, destination)
            return
        destination.mkdir()
        for child in source.iterdir():
            if not child.name.endswith((".tmp", ".lock")):
                _copy_path(child, destination / child.name)
    except FileNotFoundError:
        # The runtime can replace or remove an optional file while a backup is running.
        return


def _check_existing_backup(path: Path) -> bool:
    try:
        return not _is_link(path) and (path / _DATABASE_NAME).is_file()
    except OSError:
        return False


def _source_id(paths: AppPaths) -> str:
    return sha256(os.path.normcase(str(paths.database)).encode("utf-8")).hexdigest()[:20]


def _daily_backup_path(paths: AppPaths, today: date) -> Path:
    return paths.backups_dir / f"daily-{today.isoformat()}-{_source_id(paths)}"


def _metadata(path: Path) -> dict:
    try:
        marker = path / "backup.json"
        if _is_link(marker):
            return {}
        value = json.loads(marker.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) and value.get("version") == 1 else {}
    except (OSError, ValueError):
        return {}


def daily_backup_exists(paths: AppPaths, today: date) -> bool:
    folder = _daily_backup_path(paths, today)
    return (_check_existing_backup(folder)
            and _metadata(folder).get("source_id") == _source_id(paths))


def latest_backup(paths: AppPaths) -> Path | None:
    try:
        choices = []
        for path in paths.backups_dir.iterdir():
            if not path.name.startswith(("daily-", "manual-", "before-update-")) or not _check_existing_backup(path):
                continue
            metadata = _metadata(path)
            if path.name.startswith("before-update-") and metadata.get("type") != "before-update":
                continue
            if metadata.get("source_id") == _source_id(paths):
                choices.append(path)
        return max(choices, key=lambda path: path.stat().st_mtime, default=None)
    except OSError:
        return None


def _publish_snapshot(parent: Path, name: str, build) -> Path:
    parent = parent.resolve()
    parent.mkdir(parents=True, exist_ok=True)
    target = parent / name
    if target.parent != parent or target.exists() or target.is_symlink():
        raise FileExistsError(target)
    with tempfile.TemporaryDirectory(prefix=".daylens-snapshot-", dir=parent) as temporary:
        stage = Path(temporary) / "snapshot"
        stage.mkdir()
        build(stage)
        if target.exists() or target.is_symlink():
            raise FileExistsError(target)
        stage.rename(target)
    return target


def create_backup(
    paths: AppPaths,
    config_path: str | Path,
    *,
    today: date | None = None,
    before_update: str | None = None,
) -> Path:
    if today is not None and before_update is not None:
        raise ValueError("A backup cannot be both daily and before-update.")
    if today and daily_backup_exists(paths, today):
        return _daily_backup_path(paths, today)
    if before_update is not None:
        kind, name = "before-update", f"before-update-{before_update}"
    elif today:
        kind, name = "daily", _daily_backup_path(paths, today).name
    else:
        kind, name = "manual", f"manual-{datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex[:8]}"

    def build(stage: Path) -> None:
        # A SQLite correction and its JSON decision carry a shared commit
        # marker. Finish replay and hold the same lock during both copies.
        with state_transaction(paths.intelligence_dir):
            database.snapshot_database(paths.database, stage / _DATABASE_NAME)
            _copy_path(paths.intelligence_dir, stage / "intelligence")
        _copy_path(Path(config_path), stage / "config.yaml")
        _copy_path(Path(get_data_dir()) / "user_config.yaml", stage / "user_config.yaml")
        _copy_path(Path(get_data_dir()) / RECORDING_PREFERENCE_FILE, stage / RECORDING_PREFERENCE_FILE)
        _copy_path(paths.recovery_file, stage / _RECOVERY_NAME)
        for source, name in zip((paths.reports_dir, paths.phone_archive), _PORTABLE_DIRECTORIES[:2]):
            _copy_path(source, stage / name)
        atomic_json(stage / "backup.json", {
            "version": 1,
            "snapshot_id": uuid4().hex,
            "source_id": _source_id(paths),
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "type": kind,
        })

    return _publish_snapshot(paths.backups_dir, name, build)


def _copy_to_secondary(paths: AppPaths, source: Path, directory: str) -> Path:
    selected = Path(directory)
    if not selected.is_absolute() or not selected.is_dir():
        raise ValueError("第二备份位置不可用，请检查磁盘或网络连接。")
    root = selected.resolve(strict=True) / SECONDARY_BACKUP_FOLDER
    managed = (paths.backups_dir, paths.reports_dir, paths.phone_archive, paths.intelligence_dir)
    for folder in managed:
        resolved = folder.resolve()
        if root.is_relative_to(resolved) or resolved.is_relative_to(root):
            raise ValueError("请选择 DayLens 数据目录以外的第二备份位置。")
    if (root.exists() or root.is_symlink()) and _is_link(root):
        raise ValueError("第二备份子目录不能是链接。")

    target = root / source.name
    marker = "backup.json"
    if target.exists():
        files = (target / _DATABASE_NAME, target / marker)
        if (
            _check_existing_backup(target)
            and all(path.is_file() and not _is_link(path) for path in files)
            and (target / marker).read_bytes() == (source / marker).read_bytes()
        ):
            return target
        raise FileExistsError(f"第二备份位置已有同名备份：{target}")

    def build(stage: Path) -> None:
        # The primary snapshot has been published and is immutable.
        shutil.copy2(source / _DATABASE_NAME, stage / _DATABASE_NAME)
        for name in (*_PORTABLE_FILES, *_PORTABLE_DIRECTORIES):
            _copy_path(source / name, stage / name)
        shutil.copy2(source / marker, stage / marker)

    return _publish_snapshot(root, source.name, build)


def create_backup_with_secondary(
    paths: AppPaths,
    config_path: str | Path,
    secondary_dir: str = "",
    *,
    today: date | None = None,
) -> BackupResult:
    primary = create_backup(paths, config_path, today=today)
    if not secondary_dir:
        return BackupResult(primary)
    try:
        secondary = _copy_to_secondary(paths, primary, secondary_dir)
    except (OSError, RuntimeError, ValueError) as error:
        return BackupResult(primary, secondary_error=str(error))
    return BackupResult(primary, secondary)


def restore_backup_copy(snapshot: Path, output_parent: Path) -> Path:
    snapshot = snapshot.resolve(strict=True)
    original = snapshot / _DATABASE_NAME
    if not _check_existing_backup(snapshot) or _is_link(original):
        raise ValueError("请选择包含 usage.db 的 DayLens 备份目录。")
    output_parent = output_parent.resolve(strict=True)
    if output_parent.is_relative_to(snapshot):
        raise ValueError("请选择备份目录以外的位置来存放恢复副本。")
    name = f"restored-{datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex[:8]}"

    def build(stage: Path) -> None:
        database.snapshot_database(original, stage / _DATABASE_NAME)
        for name in (*_PORTABLE_FILES, *_PORTABLE_DIRECTORIES):
            _copy_path(snapshot / name, stage / name)
        if not (stage / _RECOVERY_NAME).exists():
            # Older upgrade backups kept the original database basename.
            legacy = sorted(snapshot.glob("*.session-recovery.json"))
            if len(legacy) == 1:
                _copy_path(legacy[0], stage / _RECOVERY_NAME)
        restored_config = stage / "user_config.yaml"
        settings = {}
        if restored_config.is_file():
            try:
                settings = _validated_user_config(yaml.safe_load(restored_config.read_text(encoding="utf-8")))
            except (ValueError, UnicodeError, yaml.YAMLError):
                restored_config.rename(stage / "user_config.original.yaml")
        settings["db_path"] = "data/usage.db"
        settings.pop("secondary_backup_dir", None)
        _atomic_write_user_config(str(restored_config), settings, backup=False)

    return _publish_snapshot(output_parent, name, build)
