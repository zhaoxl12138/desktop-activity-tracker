from datetime import date
from pathlib import Path

import pytest

from daylens import database
from daylens.repositories.settings_repository import delete_activity_logs_before
from daylens.services import settings_service
from daylens.services.intelligence_privacy import classification_payload, report_facts
from daylens.services.intelligence_state import load_settings, save_settings
from daylens.services.phone_usage import load_phone_usage, sync_phone_archive_status
from daylens.services.report_finalization import close_recorded_periods


def _add_session(db_path, session_id, *, start='09:00:00', end='09:01:00'):
    connection = database.init_db(db_path)
    try:
        connection.execute(
            '''INSERT INTO activity_sessions
               (session_id, start_time, end_time, date, process_name, category_key,
                category_name, duration_seconds, effective_seconds, engaged_seconds,
                metric_version)
               VALUES (?, ?, ?, '2025-11-10', 'Test.exe', 'work', 'Work', 60, 60, 60, 'attention-v1')''',
            (session_id, f'2025-11-10 {start}', f'2025-11-10 {end}'),
        )
        connection.commit()
    finally:
        database.close_db(connection)


def test_history_cleanup_preserves_samples_that_still_count(tmp_path):
    db_path = str(tmp_path / 'usage.db')
    _add_session(db_path, 'covered')
    connection = database.init_db(db_path)
    try:
        connection.executemany(
            '''INSERT INTO activity_logs (timestamp, date, is_effective, duration_seconds)
               VALUES (?, '2025-11-10', 1, 10)''',
            [('2025-11-10 09:00:20',), ('2025-11-10 10:00:30',)],
        )
        connection.commit()
    finally:
        database.close_db(connection)
    assert delete_activity_logs_before(db_path, '2025-12-01', preview=True) == (1, 1)
    assert delete_activity_logs_before(db_path, '2025-12-01') == (1, 1)
    assert delete_activity_logs_before(db_path, '2025-12-01', preview=True) == (0, 1)


def test_final_report_retries_late_records_and_preserves_manual_edits(tmp_path):
    db_path = str(tmp_path / 'usage.db')
    reports = tmp_path / 'reports'
    from daylens.exporter import export_markdown

    _add_session(db_path, 'initial')
    report = Path(export_markdown(db_path, '2025-11-10', reports / 'daily'))
    _add_session(db_path, 'late', start='23:59:00', end='23:59:59')

    def finish():
        return close_recorded_periods(db_path, reports, '', today=date(2025, 11, 11))

    assert finish()['generated_paths'] == [str(report)]
    assert finish()['generated_paths'] == []
    original = report.read_text(encoding='utf-8') + '\nmanual note\n'
    report.write_text(original, encoding='utf-8')
    new = Path(finish()['generated_paths'][0])
    assert 'finals-to-review' in new.parts
    assert report.read_text(encoding='utf-8') == original


def test_manual_report_regeneration_uses_candidate_for_edited_native_report(tmp_path):
    from daylens.exporter import export_markdown
    from daylens.services.report_finalization import report_status_entries, sync_managed_report

    db_path = str(tmp_path / 'usage.db')
    _add_session(db_path, 'initial')
    reports = tmp_path / 'reports'
    output = reports / 'daily'
    report = Path(export_markdown(db_path, '2025-11-10', output))
    previous = report.read_text(encoding='utf-8') + '\nmanual note\n'
    report.write_text(previous, encoding='utf-8')

    candidate = Path(export_markdown(db_path, '2025-11-10', output))

    assert candidate == reports / 'finals-to-review' / 'daily' / report.name
    assert report.read_text(encoding='utf-8') == previous
    assert report_status_entries(reports)[report.name]['review'] is True
    assert sync_managed_report(candidate, tmp_path / 'vault', reports) is None


def test_failed_report_sync_retries_without_overwriting_manual_archive(tmp_path):
    from daylens.services.report_archive import obsidian_report_destination

    db_path = str(tmp_path / 'usage.db')
    vault, reports = tmp_path / 'vault', tmp_path / 'reports'
    vault.write_text('temporarily unavailable', encoding='utf-8')
    _add_session(db_path, 'initial')
    today = date(2025, 11, 11)
    first = close_recorded_periods(db_path, reports, str(vault), today=today)
    assert first['generated_paths'] and first['sync_failures']
    vault.unlink()
    second = close_recorded_periods(db_path, reports, str(vault), today=today)
    assert second == {'generated_paths': [], 'sync_failures': []}
    archive = obsidian_report_destination('2025-11-10.md', str(vault))
    archive.write_text('manual note', encoding='utf-8')
    _add_session(db_path, 'late', start='23:59:00', end='23:59:59')
    third = close_recorded_periods(db_path, reports, str(vault), today=today)
    assert third['generated_paths'] and third['sync_failures']
    assert archive.read_text(encoding='utf-8') == 'manual note'


def test_phone_copy_will_not_replace_complete_day_with_newer_snapshot(tmp_path):
    source, local = tmp_path / 'daylog', tmp_path / 'daylens'
    today = date(2025, 11, 11)
    relative = Path('2025/2025-11/2025-11-10.md')
    (source / relative).parent.mkdir(parents=True)
    full = '---\nreceived_at: 2025-11-11T00:00:00+08:00\ncoverage: full_day\n---\n\n## App 使用时长\n\nTest (40分钟)\n'
    (source / relative).write_text(full, encoding='utf-8')
    assert sync_phone_archive_status(source, local, today).ready
    (source / relative).write_text(full.replace('00:00:00', '09:00:00').replace('full_day', 'snapshot'), encoding='utf-8')
    assert sync_phone_archive_status(source, local, today).copied == 0
    usage = load_phone_usage(local, date(2025, 11, 10), date(2025, 11, 10), complete_only=True)
    assert (usage.complete_days, usage.apps) == (1, [('Test', 2400)])


def test_cloud_privacy_masks_paths_and_excludes_apps_from_both_requests(tmp_path):
    save_settings(tmp_path, {'cloud_excluded_apps': [' Chat.EXE ']})
    settings = load_settings(tmp_path)
    records = [{'app': 'chat.exe', 'title': 'personal'},
               {'app': 'editor.exe', 'title': r'Editor C:\Private Folder\secret file.md'}]
    for payload in (classification_payload(records, settings), report_facts(records, settings)):
        assert [row['app'] for row in payload] == ['editor.exe']
        assert 'secret' not in payload[0]['title']
    assert report_facts([{'app': 'chat.exe', 'seconds': 6}], settings) == []


def test_database_switch_marker_restores_only_matching_database(tmp_path, monkeypatch):
    monkeypatch.setattr(settings_service, 'get_data_dir', lambda: str(tmp_path))
    monkeypatch.setattr(settings_service, 'preflight_database_selection', lambda *_: None)
    saved = []
    monkeypatch.setattr(settings_service, 'save_user_config', saved.append)
    old, new = str(tmp_path / 'old.db'), str(tmp_path / 'new.db')
    settings_service.commit_database_switch(old, new)
    assert not settings_service.finish_database_switch(old, rollback=True)
    assert settings_service.finish_database_switch(new, rollback=True)
    assert saved == [{'db_path': new}, {'db_path': old}]


def test_invalid_new_database_is_rejected_before_a_switch(tmp_path, monkeypatch):
    from daylens.services import bootstrap_runtime_service
    from daylens.app_paths import AppPaths

    malformed = tmp_path / 'malformed.db'
    malformed.write_text('not a database', encoding='utf-8')
    monkeypatch.setattr(bootstrap_runtime_service, 'resolve_runtime_paths',
                        lambda config: AppPaths.from_database(config['db_path']))
    with pytest.raises(Exception, match='database'):
        settings_service.preflight_database_selection(str(tmp_path / 'old.db'), str(malformed))
