import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from daylens.gui.widgets.intelligence_settings import IntelligenceSettings
from daylens.services.intelligence_privacy import classification_payload, privacy_revision, report_facts
from daylens.services.intelligence_state import (
    DEFAULT_SETTINGS,
    atomic_json,
    load_settings,
    save_settings,
    title_context,
)


def test_legacy_exclusions_survive_upgrade_and_save(tmp_path):
    atomic_json(tmp_path / "settings.json", {
        "enabled": True,
        "excluded_apps": ["secret.exe"],
        "excluded_words": ["私人"],
    })
    loaded = load_settings(tmp_path)
    assert loaded["enabled"] is True
    assert loaded["cloud_excluded_apps"] == ["secret.exe"]
    assert loaded["cloud_excluded_words"] == ["私人"]
    assert "excluded_apps" not in loaded
    assert "excluded_words" not in loaded
    save_settings(tmp_path, loaded)
    persisted = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert "excluded_apps" not in persisted
    assert "excluded_words" not in persisted
    assert load_settings(tmp_path) == loaded


def test_legacy_exclusions_block_outbound_but_allow_local_rules():
    settings = dict(DEFAULT_SETTINGS, excluded_apps=["secret.exe"], excluded_words=["私人"])
    context = title_context("secret.exe", "私人 a@example.com 13812345678", settings, "v1")
    assert context is not None
    assert "example.com" not in context["title"]
    assert "13812345678" not in context["title"]
    assert privacy_revision(settings) != privacy_revision(DEFAULT_SETTINGS)
    assert title_context("secret.exe", "公开", settings, "outbound") is None
    assert title_context("editor.exe", "私人事项", settings, "privacy") is None
    rows = [
        {"id": "secret-app", "app": "secret.exe", "title": "公开"},
        {"id": "secret-word", "app": "editor.exe", "title": "私人事项"},
        {"id": "public", "app": "editor.exe", "title": "公开事项", "recent_titles": [
            {"app": "editor.exe", "title": "私人事项"},
        ]},
    ]
    assert [(fact["id"], fact["recent_titles"]) for fact in classification_payload(rows, settings)] == [
        ("public", []),
    ]
    assert [fact["id"] for fact in report_facts(rows[:2], settings)] == []


def test_ai_settings_widget_loads_and_saves_cloud_exclusions(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "daylens.gui.widgets.intelligence_settings.credentials.read_key",
        lambda: None,
    )
    atomic_json(tmp_path / "settings.json", {"excluded_apps": ["old.exe"], "excluded_words": ["旧关键词"]})
    app = QApplication.instance() or QApplication([])
    widget = IntelligenceSettings(directory=tmp_path)
    try:
        assert widget.cloud_exclusions.text() == "old.exe"
        assert widget.cloud_excluded_words.text() == "旧关键词"
        widget.cloud_exclusions.setText("new.exe")
        widget._save()
        settings = load_settings(tmp_path)
        assert settings["cloud_excluded_apps"] == ["new.exe"]
        assert settings["cloud_excluded_words"] == ["旧关键词"]
    finally:
        widget.timer.stop()
        widget.close()
        widget.deleteLater()
        app.processEvents()
