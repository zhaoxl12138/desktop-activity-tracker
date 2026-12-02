from datetime import date
from pathlib import Path

import pytest

from daylens import database, exporter
from daylens.services import report_freshness_service
from daylens.services.daily_goal_service import GoalStore
from daylens.services.report_finalization import approve_report_candidate, close_recorded_periods
from daylens.services.report_preview_service import PreviewCache
from daylens.services.report_sections import report_file_identity
from daylens.services.task_decision_service import TaskDecisionStore


def test_goal_assignment_only_invalidates_current_report_and_refreshes_completed_report(tmp_path):
    db = str(tmp_path / "usage.db")
    conn = database.init_db(db)
    conn.execute("""
        INSERT INTO activity_sessions (
            session_id, date, start_time, end_time, category_key, process_name, normalized_title,
            duration_seconds, effective_seconds, engaged_seconds, passive_seconds, idle_seconds,
            metric_version, classification_version
        ) VALUES ('s1', '2026-10-22', '2026-10-22 09:00:00', '2026-10-22 09:01:00',
                  'coding', 'code.exe', 'Coding', 60, 60, 60, 0, 0, 'attention-v1', 'rules-test')
    """)
    conn.commit()
    conn.close()
    goals = GoalStore(tmp_path / "intelligence")
    goals.save_day("2026-10-22", [{
        "id":"g1", "type":"time_commitment", "title":"Assignment goal",
        "target_kind":"task", "target_id":"task1", "target_minutes":10,
        "confirmed":False, "confirmed_at":None,
    }], expected_revision=0)
    root = tmp_path / "reports"
    report, = map(Path, close_recorded_periods(db, root, "", today=date(2026,10,23))["generated_paths"])
    saved = report.read_bytes()
    cache = PreviewCache(root, preview_limits=False)
    assert report_freshness_service.load_report_freshness(db, report, cache)["level"] == "none"

    task_store = TaskDecisionStore(tmp_path / "intelligence")
    task_store.apply("confirm", ["s1"], "task1", expected_revision=0)
    state = report_freshness_service.load_report_freshness(db, report, cache)
    assert state["label"] == "原生目标依据已变化"
    assert report.read_bytes() == saved
    assert close_recorded_periods(db, root, "", today=date(2026,10,23))["generated_paths"] == [str(report)]
    assert "少 9分" in report.read_text(encoding="utf-8")

    # A change after candidate generation blocks approval independently of file identity.
    original = report.read_bytes() + b"\nuser change\n"
    report.write_bytes(original)
    candidate = Path(exporter.export_markdown(db, "2026-10-22", root / "daily"))
    vault = tmp_path / "vault"
    assert exporter.sync_to_obsidian(candidate, vault, strict=True) is None
    assert not vault.exists()
    task_store.apply("move", ["s1"], "task2", expected_revision=1)
    with pytest.raises(ValueError, match="目标依据已变化"):
        approve_report_candidate(report, candidate, root, vault, report_file_identity(candidate), db_path=db)
    assert report.read_bytes() == original


def test_external_editor_update_during_report_generation_is_preserved(tmp_path, monkeypatch):
    db = str(tmp_path / "usage.db")
    database.init_db(db).close()
    daily = tmp_path / "reports" / "daily"
    report = Path(exporter.export_markdown(db, "2026-10-22", daily))
    changed = report.read_bytes() + b"\nuser changed during generation\n"
    original_annotator = report_freshness_service.annotate_summary_freshness

    def edit(db_path, content):
        report.write_bytes(changed)
        return original_annotator(db_path, content)

    monkeypatch.setattr(report_freshness_service, "annotate_summary_freshness", edit)
    with pytest.raises(OSError, match="原稿已更新"):
        exporter.export_markdown(db, "2026-10-22", daily)
    assert report.read_bytes() == changed