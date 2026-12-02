from datetime import date
from pathlib import Path

from daylens import database, exporter
from daylens.services.daily_goal_service import GoalStore


def _time_goal():
    return {"id": "g1", "type": "time_commitment", "title": "驱动学习",
            "target_kind": "category", "target_id": "coding", "target_minutes": 90,
            "confirmed": False, "confirmed_at": None}


def _outcome_goal():
    return {"id": "g2", "type": "outcome", "title": "完成笔记",
            "target_kind": None, "target_id": None, "target_minutes": None,
            "confirmed": True, "confirmed_at": "2026-10-22T22:00:00"}


def test_weekly_review_preserves_plan_input_and_user_confirmation_separately():
    from daylens.services.daily_goal_service import build_weekly_review

    dates = [date.fromisocalendar(2026, 43, weekday).isoformat()
             for weekday in range(1, 8)]
    state = {"version": 1, "revision": 1,
             "days": {"2026-10-22": [_time_goal(), _outcome_goal()]}}
    review = build_weekly_review(dates, state, [], {})
    assert review["goal_count"] == 2
    assert review["rows"][0]["planned_seconds"] == 5400
    assert review["rows"][0]["actual_seconds"] is None
    assert review["rows"][1]["outcome_evidence"] == "用户确认"
    assert review["rows"][1]["actual_seconds"] is None


def test_generated_weekly_report_adds_goal_section_even_without_sessions(tmp_path):
    db_path = tmp_path / "usage.db"
    database.init_db(str(db_path)).close()
    store = GoalStore(tmp_path / "intelligence")
    store.save_day("2026-10-22", [_time_goal(), _outcome_goal()],
                   expected_revision=0)
    store.confirm_outcome("2026-10-22", "g2", True, expected_revision=1)
    report = exporter.export_weekly_report(str(db_path), 2026, 43,
                                           str(tmp_path / "reports"))
    content = Path(report).read_text(encoding="utf-8")
    assert "计划 / 投入 / 已确认成果" in content
    assert "驱动学习" in content
    assert "证据不足" in content
    assert "完成笔记" in content and "用户确认" in content


def test_optional_weekly_goals_degrade_when_plan_state_is_unreadable(tmp_path):
    db_path = tmp_path / "usage.db"
    database.init_db(str(db_path)).close()
    store = GoalStore(tmp_path / "intelligence")
    store.path.parent.mkdir(parents=True)
    store.path.write_text("{", encoding="utf-8")
    path = exporter.export_weekly_report(str(db_path), 2026, 43, tmp_path / "reports")
    assert "目标数据暂不可读" in Path(path).read_text(encoding="utf-8")


def test_weekly_goal_table_shows_difference(tmp_path):
    db_path = tmp_path / "usage.db"
    conn = database.init_db(str(db_path))
    conn.execute("""
        INSERT INTO activity_sessions (
            session_id, date, start_time, end_time, category_key, process_name, normalized_title,
            duration_seconds, effective_seconds, engaged_seconds, passive_seconds, idle_seconds,
            metric_version, classification_version
        ) VALUES ('s1', '2026-10-22', '2026-10-22 09:00:00', '2026-10-22 09:01:00',
                  'coding', 'code.exe', 'Camera', 60, 60, 60, 0, 0, 'attention-v1', 'rules-test')
    """)
    conn.commit()
    conn.close()
    GoalStore(tmp_path / "intelligence").save_day(
        "2026-10-22", [_time_goal()], expected_revision=0)
    report = Path(exporter.export_weekly_report(str(db_path), 2026, 43, tmp_path / "reports"))
    content = report.read_text(encoding="utf-8")
    assert "偏差" in content
    assert "少 1时29分" in content
