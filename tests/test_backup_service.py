from datetime import date

import pytest
import yaml

from daylens import database
from daylens.app_paths import AppPaths
from daylens.services import backup_service


def test_daily_backup_and_restore_keep_database_and_sidecars(tmp_path, monkeypatch):
    live = tmp_path / "live"
    live.mkdir()
    paths = AppPaths.from_database(live / "custom.db")
    config = tmp_path / "config.yaml"
    config.write_text("db_path: custom.db", encoding="utf-8")
    for folder, name in ((paths.reports_dir, "report.md"), (paths.phone_archive, "phone.md"),
                         (paths.intelligence_dir, "settings.json")):
        folder.mkdir()
        (folder / name).write_text("fixture", encoding="utf-8")
    paths.recovery_file.write_text("recovery fixture", encoding="utf-8")
    (live / "user_config.yaml").write_text(
        "theme: dark\ndb_path: D:/Old/custom.db\nsecondary_backup_dir: E:/Old", encoding="utf-8",
    )
    (live / "recording-preference.json").write_text('{"paused": true}', encoding="utf-8")
    monkeypatch.setattr(backup_service, "get_data_dir", lambda: str(live))

    connection = database.init_db(str(paths.database))
    try:
        connection.execute("INSERT INTO settings (key,value) VALUES ('backup-fixture','saved')")
        connection.commit()
        connection.execute("INSERT INTO settings (key,value) VALUES ('uncommitted','skip')")
        today = date(2026, 12, 1)
        snapshot = backup_service.create_backup(paths, config, today=today)
        assert backup_service.create_backup(paths, config, today=today) == snapshot
        assert backup_service.latest_backup(paths) == snapshot
        restored = backup_service.restore_backup_copy(snapshot, tmp_path)
        assert restored != live and restored != snapshot
        assert database.load_settings(str(restored / "usage.db")).get("backup-fixture") == "saved"
        assert "uncommitted" not in database.load_settings(str(restored / "usage.db"))
        for relative in ("config.yaml", "usage.db.session-recovery.json", "recording-preference.json",
                         "reports/report.md", "iphone-screen-time/phone.md", "intelligence/settings.json"):
            assert (restored / relative).read_bytes() == (snapshot / relative).read_bytes()
        assert (snapshot / "user_config.yaml").read_bytes() == (live / "user_config.yaml").read_bytes()
        restored_settings = yaml.safe_load((restored / "user_config.yaml").read_text(encoding="utf-8"))
        assert restored_settings["db_path"] == "data/usage.db"
        assert restored_settings["theme"] == "dark"
        assert "secondary_backup_dir" not in restored_settings
        (restored / "reports/report.md").write_text("modified", encoding="utf-8")
        assert (paths.reports_dir / "report.md").read_text(encoding="utf-8") == "fixture"
    finally:
        connection.rollback()
        database.close_db(connection)


def test_daily_backup_retries_secondary_after_reconnect(tmp_path, monkeypatch):
    paths = AppPaths.from_database(tmp_path / "live" / "usage.db")
    paths.database.parent.mkdir()
    database.close_db(database.init_db(str(paths.database)))
    monkeypatch.setattr(backup_service, "get_data_dir", lambda: str(paths.database.parent))
    secondary = tmp_path / "external"
    today = date(2026, 12, 1)

    def backup():
        return backup_service.create_backup_with_secondary(
            paths, tmp_path / "config.yaml", str(secondary), today=today,
        )

    offline = backup()
    assert offline.primary.is_dir() and offline.secondary is None
    assert offline.secondary_error and not secondary.exists()

    secondary.mkdir()
    online = backup()
    assert online.primary == offline.primary and not online.secondary_error
    assert online.secondary.parent == secondary / backup_service.SECONDARY_BACKUP_FOLDER
    assert (online.primary / "usage.db").read_bytes() == (online.secondary / "usage.db").read_bytes()
    assert backup() == online

    (online.secondary / "backup.json").write_text("other snapshot", encoding="utf-8")
    conflict = backup()
    assert conflict.primary == online.primary and conflict.secondary_error
    assert (online.secondary / "backup.json").read_text(encoding="utf-8") == "other snapshot"


def test_restore_refuses_destination_inside_backup_and_invalid_database(tmp_path):
    root = tmp_path / "snapshot"
    root.mkdir()
    (root / "usage.db").write_bytes(b"invalid")
    with pytest.raises(ValueError, match="备份目录以外"):
        backup_service.restore_backup_copy(root, root)
    with pytest.raises(Exception, match="database"):
        backup_service.restore_backup_copy(root, tmp_path)
    assert list(tmp_path.glob("restored-*")) == []
    assert list(tmp_path.glob(".daylens-snapshot-*")) == []
