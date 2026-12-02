from pathlib import Path

from daylens import database, exporter


def test_historical_daily_export_uses_requested_day_only(tmp_path):
    db = str(tmp_path / "usage.db")
    conn = database.init_db(db)
    conn.executemany("""
        INSERT INTO activity_sessions (
            session_id, date, start_time, end_time, category_key, process_name,
            duration_seconds, effective_seconds, engaged_seconds, passive_seconds, idle_seconds,
            metric_version, classification_version
        ) VALUES (?, ?, ?, ?, 'coding', ?, 60, 60, 60, 0, 0, 'attention-v1', 'rules-test')
    """, [
        ("older", "2026-07-12", "2026-07-12 10:00:00", "2026-07-12 10:01:00", "historical.exe"),
        ("newer", "2026-07-13", "2026-07-13 10:00:00", "2026-07-13 10:01:00", "later.exe"),
    ])
    conn.commit()
    conn.close()

    output = Path(exporter.export_markdown(db, "2026-07-12", tmp_path / "reports"))
    content = output.read_text(encoding="utf-8")
    assert "historical.exe" in content
    assert "later.exe" not in content
    assert "## 目标与成果" in content
    assert "效率评分" not in content
