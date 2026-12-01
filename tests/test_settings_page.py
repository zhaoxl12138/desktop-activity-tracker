from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QPushButton, QGroupBox, QLabel

from daylens.gui.pages import settings as settings_page_module
from daylens.gui.pages.settings import SettingsPage
from daylens.gui.main_window import MainWindow
from daylens.services import settings_service


class DummyWorker:
    def __init__(self):
        self.settings_updated = False

    def update_settings(self, _config):
        self.settings_updated = True


def _build_page(tmp_path, monkeypatch, background_tasks=None):
    old_db = tmp_path / "usage.db"
    config = {
        "db_path": str(old_db),
        "obsidian_output_path": "",
        "tracker": {"sample_interval_seconds": 1, "idle_threshold_seconds": 60},
    }
    monkeypatch.setattr(settings_service, "load_page_config", lambda *_: dict(config))
    monkeypatch.setattr(settings_service, "preflight_database_selection", lambda *_: None)
    monkeypatch.setattr(
        settings_service,
        "save_page_config",
        lambda **kwargs: {
            **config,
            "db_path": kwargs["new_db_path"],
            "obsidian_output_path": kwargs["obsidian_output_path"],
        },
    )
    monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: None)
    app = QApplication.instance() or QApplication([])
    worker = DummyWorker()
    page = SettingsPage(
        str(tmp_path / "config.yaml"),
        str(old_db),
        str(tmp_path / "reports"),
        worker,
        background_tasks,
    )
    monkeypatch.setattr(page, "_toggle_startup", lambda enabled: bool(enabled))
    return app, page, worker, old_db


def test_database_path_change_requests_restart_instead_of_hot_reload(tmp_path, monkeypatch):
    app, page, worker, _old_db = _build_page(tmp_path, monkeypatch)
    emissions = []
    page.restart_requested.connect(lambda: emissions.append(True))
    page.edit_db.setText(str(tmp_path / "new.db"))

    page._save_all()
    app.processEvents()

    assert emissions == [True]
    assert worker.settings_updated is False
    page.deleteLater()


def test_equivalent_database_path_keeps_hot_reload(tmp_path, monkeypatch):
    app, page, worker, old_db = _build_page(tmp_path, monkeypatch)
    emissions = []
    page.restart_requested.connect(lambda: emissions.append(True))
    page.edit_db.setText(str(old_db))

    page._save_all()
    app.processEvents()

    assert emissions == []
    assert worker.settings_updated is True
    page.deleteLater()


def test_database_browser_selects_a_db_file(tmp_path, monkeypatch):
    _app, page, _worker, _old_db = _build_page(tmp_path, monkeypatch)
    selected = str(tmp_path / "selected.db")
    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        lambda *args, **kwargs: (selected, "SQLite 数据库 (*.db)"),
    )

    page._browse_database()

    assert page.edit_db.text() == selected
    page.deleteLater()


def test_failed_startup_shortcut_is_saved_as_disabled(tmp_path, monkeypatch):
    _app, page, _worker, _old_db = _build_page(tmp_path, monkeypatch)
    captured = {}

    def fake_save(**kwargs):
        captured.update(kwargs)
        return {"db_path": kwargs["new_db_path"], "obsidian_output_path": ""}

    monkeypatch.setattr(settings_service, "save_page_config", fake_save)
    monkeypatch.setattr(page, "_toggle_startup", lambda _enabled: False)
    page.chk_startup.setChecked(True)

    page._save_all()

    assert captured["startup_enabled"] is False
    assert page.chk_startup.isChecked() is False
    page.deleteLater()


def test_watchdog_checkbox_defaults_off_and_persists_changes(tmp_path, monkeypatch):
    _app, page, _worker, _old_db = _build_page(tmp_path, monkeypatch)
    saved = []

    def fake_save(**kwargs):
        saved.append(kwargs["watchdog_enabled"])
        return dict(page.config)

    monkeypatch.setattr(settings_service, "save_page_config", fake_save)
    assert not page.chk_watchdog.isChecked()

    page.chk_watchdog.setChecked(True)
    page._save_all()
    page.chk_watchdog.setChecked(False)
    page._save_all()

    assert saved == [True, False]
    page.deleteLater()


def test_successful_save_emits_complete_saved_config(tmp_path, monkeypatch):
    app, page, _worker, _old_db = _build_page(tmp_path, monkeypatch)
    saved = []
    page.config_saved.connect(saved.append)
    page.edit_obsidian.setText("E:/vault/reports")

    page._save_all()
    app.processEvents()

    assert saved[0]["obsidian_output_path"] == "E:/vault/reports"
    page.deleteLater()


def test_goal_boundaries_default_and_are_saved(tmp_path, monkeypatch):
    _app, page, _worker, _old_db = _build_page(tmp_path, monkeypatch)
    captured = {}

    def fake_save(**kwargs):
        captured.update(kwargs)
        return {"db_path": kwargs["new_db_path"], "obsidian_output_path": ""}

    monkeypatch.setattr(settings_service, "save_page_config", fake_save)

    assert page.spin_weekday_entertainment.value() == 60
    assert page.spin_weekend_entertainment.value() == 120
    page.spin_weekday_entertainment.setValue(75)
    page.spin_weekend_entertainment.setValue(0)
    page._save_all()

    assert captured["weekday_entertainment_limit_minutes"] == 75
    assert captured["weekend_entertainment_limit_minutes"] == 0
    page.deleteLater()


def test_main_window_propagates_saved_config_to_live_consumers():
    reports_page = SimpleNamespace(obsidian_path="old")
    tray = SimpleNamespace(config={"obsidian_output_path": "old"})
    holder = SimpleNamespace(
        config={}, pages={"reports": reports_page}, tray=tray,
        _update_current_status_hint=lambda: None,
    )
    config = {"obsidian_output_path": "E:/vault/reports"}

    MainWindow._apply_saved_config(holder, config)

    assert holder.config is config
    assert reports_page.obsidian_path == "E:/vault/reports"
    assert tray.config is config


def test_report_directory_is_read_only_without_browse_action(tmp_path, monkeypatch):
    _app, page, _worker, _old_db = _build_page(tmp_path, monkeypatch)

    browse_buttons = [button for button in page.findChildren(QPushButton) if button.text() == "..."]

    assert page.edit_reports.isReadOnly() is True
    assert len(browse_buttons) == 2
    page.deleteLater()


def test_settings_cards_keep_titles_separate_and_compact_at_narrow_and_wide_sizes(tmp_path, monkeypatch):
    app, page, _worker, _old_db = _build_page(tmp_path, monkeypatch)
    try:
        for width, height in ((660, 480), (900, 720), (1600, 900)):
            page.resize(width, height)
            page.show()
            app.processEvents()
            for group in page.findChildren(QGroupBox):
                item = group.layout().itemAt(0)
                while item.widget() is None and item.layout() is not None:
                    item = item.layout().itemAt(0)
                first = item.widget()
                assert first is not None
                top = first.mapTo(group, first.rect().topLeft()).y()
                assert group.fontMetrics().height() + 4 <= top <= 38
            for label_text, edit in (("数据库路径:", page.edit_db),
                                     ("日报输出路径:", page.edit_reports),
                                     ("Obsidian 输出路径:", page.edit_obsidian)):
                label = next(label for label in page.findChildren(QLabel)
                             if label.text() == label_text)
                assert label.maximumWidth() > 120
                assert label.width() >= label.sizeHint().width()
                assert label.geometry().right() + 4 < edit.geometry().left()
    finally:
        page.close()
        page.deleteLater()


def test_monthly_ai_cost_is_at_page_bottom_and_updates_with_existing_budget_snapshot(tmp_path, monkeypatch):
    from daylens.gui.widgets import intelligence_settings as intelligence_module

    snapshot = {'cost_micros': 297000, 'budget_micros': 4_000_000,
                'today_titles': 8, 'today_requests': 10}
    monkeypatch.setattr(intelligence_module.IntelligenceBudget, 'snapshot', lambda self: dict(snapshot))
    _app, page, _worker, _old_db = _build_page(tmp_path, monkeypatch)
    try:
        assert '¥0.297' in page.monthly_ai_cost.text()
        assert '¥4.00' in page.monthly_ai_cost.text()
        assert page.monthly_ai_cost.geometry().top() >= page.intelligence_settings.geometry().bottom()
        assert '今日 8/30 个标题' in page.intelligence_settings.usage.text()
        assert '本月保守估算' not in page.intelligence_settings.usage.text()
        snapshot['cost_micros'] = 351000
        page.intelligence_settings._refresh_usage()
        assert '¥0.351' in page.monthly_ai_cost.text()
    finally:
        page.deleteLater()


def test_unreadable_ai_budget_footer_does_not_claim_zero_spend(tmp_path, monkeypatch):
    from daylens.gui.widgets import intelligence_settings as intelligence_module

    def unreadable(_self):
        raise OSError('budget unavailable')

    monkeypatch.setattr(intelligence_module.IntelligenceBudget, 'snapshot', unreadable)
    _app, page, _worker, _old_db = _build_page(tmp_path, monkeypatch)
    try:
        assert '暂不可读' in page.monthly_ai_cost.text()
        assert '¥0' not in page.monthly_ai_cost.text()
    finally:
        page.deleteLater()


def test_settings_data_quality_action_offers_preview_and_repair(tmp_path, monkeypatch):
    _app, page, _worker, _old_db = _build_page(tmp_path, monkeypatch)
    inspections = []
    page.config["tracker"]["sample_interval_seconds"] = 7
    monkeypatch.setattr(
        settings_page_module,
        "inspect_data_quality",
        lambda path, **kwargs: inspections.append((path, kwargs)) or {
            "issue_count": 0,
            "checked_sessions": 0,
            "score": 100,
        },
    )
    monkeypatch.setattr(
        settings_page_module,
        "preview_repairable_sessions",
        lambda _path: {"repairable_count": 0},
    )

    labels = [button.text() for button in page.findChildren(QPushButton)]
    page._check_data_quality()

    assert "预览并修复数据" in labels
    assert inspections == [
        (
            page.db_path,
            {"sample_interval_seconds": 7},
        )
    ]
    page.deleteLater()


def test_settings_data_quality_check_is_queued(tmp_path, monkeypatch):
    class FakeQueue:
        def __init__(self):
            self.submissions = []

        def submit(self, key, task):
            self.submissions.append((key, task))
            return True

    _app, page, _worker, _old_db = _build_page(
        tmp_path,
        monkeypatch,
        background_tasks=FakeQueue(),
    )

    page._check_data_quality()

    assert [key for key, _task in page.background_tasks.submissions] == [
        "settings:quality-inspect"
    ]
    assert page.btn_quality.isEnabled() is False
    page.deleteLater()


def test_data_quality_repair_without_background_queue_uses_page_database(tmp_path, monkeypatch):
    _app, page, _worker, old_db = _build_page(tmp_path, monkeypatch)
    repaired_paths = []
    inspected_paths = []
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.Yes,
    )
    monkeypatch.setattr(
        settings_page_module,
        "repair_legacy_session_data",
        lambda path, **_kwargs: repaired_paths.append(path) or {"repaired": 1},
    )
    monkeypatch.setattr(
        settings_page_module,
        "inspect_data_quality",
        lambda path, **_kwargs: inspected_paths.append(path) or {
            "issue_count": 0,
            "checked_sessions": 1,
            "score": 100,
        },
    )
    monkeypatch.setattr(page, "_show_quality_repair_result", lambda _payload: None)

    page._show_quality_result(
        {
            "result": {"issue_count": 1},
            "preview": {
                "repairable_count": 1,
                "dates": ["2026-10-29"],
                "duplicate_idle_seconds": 60,
            },
        },
        1,
    )

    assert repaired_paths == [str(old_db)]
    assert inspected_paths == [str(old_db)]
    page.deleteLater()
