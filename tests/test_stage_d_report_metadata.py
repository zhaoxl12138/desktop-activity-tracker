from datetime import datetime
import json
from pathlib import Path
import re

from daylens import database, exporter
from daylens.services import report_v2_service


def _clock(monkeypatch, now):
    class FixedDateTime(datetime):
        @classmethod
        def now(cls):
            return now

    monkeypatch.setattr(report_v2_service, "datetime", FixedDateTime)


def test_daily_metadata_marks_current_day_in_progress(tmp_path, monkeypatch):
    _clock(monkeypatch, datetime(2026, 10, 20, 22, 59))
    db = str(tmp_path / "usage.db")
    database.init_db(db).close()
    report = Path(exporter.export_markdown(db, "2026-10-20", tmp_path / "reports"))
    content = report.read_text(encoding="utf-8")
    meta = json.loads(re.search(r"<!-- daylens-report:(.*?) -->", content)[1])
    assert meta["format"] == "report-v2"
    assert meta["dates"] == ["2026-10-20"]
    assert "（进行中）" in content
    assert "> 原生报告生成：2026-10-20 22:59:00" in content


def test_completed_metadata_matches_requested_week(tmp_path, monkeypatch):
    _clock(monkeypatch, datetime(2026, 10, 20, 8))
    db = str(tmp_path / "usage.db")
    database.init_db(db).close()
    report = Path(exporter.export_weekly_report(db, 2026, 42, tmp_path / "reports"))
    content = report.read_text(encoding="utf-8")
    assert "> 统计范围：2026-10-12 ～ 2026-10-18" in content
    assert "（进行中）" not in content
