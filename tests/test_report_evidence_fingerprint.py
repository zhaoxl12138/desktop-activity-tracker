import sqlite3
from datetime import date
from pathlib import Path

from daylens import database, exporter
from daylens.services.report_evidence_service import evidence_fingerprint, report_dates
from daylens.services.report_freshness_service import report_freshness
from daylens.services.report_sections import attach_summary


def _insert(conn, category="other", version="rules-a"):
    conn.execute(
        """
        INSERT INTO activity_sessions (
            session_id,start_time,end_time,date,process_name,window_title,
            category_key,category_name,duration_seconds,effective_seconds,
            engaged_seconds,passive_seconds,idle_seconds,metric_version,
            classification_version
        ) VALUES ('s1','2026-10-20 09:00:00','2026-10-20 09:10:00',
                  '2026-10-20','app.exe','Title',?,?,600,600,600,0,0,
                  'attention-v1',?)
        """,
        (category, category, version),
    )
    conn.commit()


def test_report_fingerprint_changes_after_category_only_correction(tmp_path):
    db = tmp_path / "usage.db"
    conn = database.init_db(str(db))
    _insert(conn)
    before = evidence_fingerprint(str(db), "daily", ["2026-10-20"])

    conn.execute(
        "UPDATE activity_sessions SET category_key='gaming', "
        "category_name='游戏娱乐', classification_version='manual-correction-v1'"
    )
    conn.commit()
    after = evidence_fingerprint(str(db), "daily", ["2026-10-20"])
    conn.close()

    assert before != after


def test_report_fingerprint_uses_explicit_policy_and_source_columns(tmp_path):
    db = tmp_path / "usage.db"
    conn = database.init_db(str(db))
    _insert(conn)
    conn.execute(
        "UPDATE activity_sessions SET classification_policy_version=?, "
        "classification_source=?",
        ("policy-v1", "local_rule"),
    )
    conn.commit()
    before = evidence_fingerprint(str(db), "daily", ["2026-10-20"])

    conn.execute(
        "UPDATE activity_sessions SET classification_policy_version=?, "
        "classification_source=?",
        ("policy-v2", "manual"),
    )
    conn.commit()
    after = evidence_fingerprint(str(db), "daily", ["2026-10-20"])
    conn.close()

    assert before != after


def _export_with_summary(tmp_path, fingerprint):
    path = Path(exporter.export_markdown(
        str(tmp_path / "usage.db"), "2026-10-20", tmp_path / "reports",
    ))
    attach_summary(path, "原有汇总", {
        "kind": "daily", "period": "2026-10-20", "evidence_fingerprint": fingerprint,
    })
    return path


def test_report_status_marks_ready_review_stale_when_evidence_changed(tmp_path):
    db = tmp_path / "usage.db"
    conn = database.init_db(str(db))
    _insert(conn)
    conn.close()
    report = _export_with_summary(tmp_path, "old")
    assert report_freshness(str(db), report.read_text(encoding="utf-8"))["level"] == "stale"


def test_report_status_keeps_ready_summary_when_fingerprint_read_fails(tmp_path, monkeypatch):
    from daylens.services import report_evidence_service

    db = tmp_path / "usage.db"
    conn = database.init_db(str(db))
    _insert(conn)
    conn.close()
    report = _export_with_summary(tmp_path, "stored")
    before = report.read_bytes()
    monkeypatch.setattr(
        report_evidence_service,
        "evidence_fingerprint",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(sqlite3.Error("locked")),
    )

    assert report_freshness(str(db), before.decode("utf-8"))["level"] == "unverifiable"
    assert report.read_bytes() == before


def test_report_dates_use_exact_daily_weekly_and_monthly_periods():
    assert report_dates("daily", date(2026, 10, 20)) == ["2026-10-20"]
    assert report_dates("weekly", date(2026, 10, 25)) == [
        f"2026-10-{day:02d}" for day in range(19, 26)
    ]
    assert report_dates("monthly", date(2026, 10, 31))[0] == "2026-10-01"
    assert report_dates("monthly", date(2026, 10, 31))[-1] == "2026-10-31"
