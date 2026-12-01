from __future__ import annotations


def test_periodic_sync_failure_does_not_skip_later_reports(tmp_path, monkeypatch):
    from daylens.services import intelligence_report_schedule, report_finalization, reports_service
    paths = [str(tmp_path / '2026-10-28.md'), str(tmp_path / '2026-10-29.md')]
    monkeypatch.setattr(reports_service, 'auto_generate_current_reports', lambda *_a: paths)
    monkeypatch.setattr(intelligence_report_schedule, 'run_scheduled_reviews',
                        lambda *_a, **_k: {'generated_paths': []})
    attempts = []
    def sync(path, _destination, _reports_dir):
        attempts.append(path)
        if path == paths[0]:
            raise PermissionError('vault denied')
    monkeypatch.setattr(report_finalization, 'sync_managed_report', sync)
    result = reports_service.execute_report_job(reports_service.ReportJob(
        'periodic', str(tmp_path / 'usage.db'), str(tmp_path), str(tmp_path / 'vault'),
    ))
    assert attempts == paths
    assert result['generated_paths'] == paths
    assert result['sync_failures'] == [{'path': paths[0], 'error': 'vault denied'}]


def test_quick_job_discloses_unsynced_native_report(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from daylens import database
    from daylens.gui import main_window
    from daylens.services import report_finalization, reports_service
    db = str(tmp_path / 'usage.db')
    database.init_db(db).close()
    def fail(*_a):
        raise PermissionError('vault cleanup denied')
    monkeypatch.setattr(report_finalization, 'sync_managed_report', fail)
    result = reports_service.execute_report_job(reports_service.ReportJob(
        'quick', db, str(tmp_path), str(tmp_path / 'vault'),
    ))
    assert 'vault cleanup denied' in result.get('sync_error', '')
    messages = []
    monkeypatch.setattr(main_window.QMessageBox, 'information', lambda *_a: messages.append('success'))
    monkeypatch.setattr(main_window.QMessageBox, 'warning', lambda *_a: messages.append('partial'))
    main_window.MainWindow._on_background_task_completed(SimpleNamespace(), 'report:quick', result)
    assert messages == ['partial']


def test_periodic_report_job_generates_and_syncs_in_worker_context(
    tmp_path,
    monkeypatch,
):
    from daylens.services import report_finalization, reports_service
    from daylens.services.reports_service import ReportJob, execute_report_job

    generated = [str(tmp_path / "weekly.md"), str(tmp_path / "monthly.md")]
    synced = []
    monkeypatch.setattr(
        reports_service,
        "auto_generate_current_reports",
        lambda *_args, **_kwargs: generated,
    )
    monkeypatch.setattr(
        report_finalization,
        "sync_managed_report",
        lambda path, destination, _reports_dir: synced.append((path, destination)),
    )
    job = ReportJob(
        kind="periodic",
        db_path="usage.db",
        reports_dir=str(tmp_path),
        obsidian_path="D:/Notes",
    )

    result = execute_report_job(job)

    assert job.key == "report:periodic"
    assert result == {
        "kind": "periodic",
        "generated_paths": generated,
    }
    assert synced == [
        (generated[0], "D:/Notes"),
        (generated[1], "D:/Notes"),
    ]


def test_quick_report_job_returns_manual_export_result(tmp_path, monkeypatch):
    from daylens.services import report_finalization, reports_service
    from daylens.services.reports_service import ReportJob, execute_report_job

    report_path = str(tmp_path / "daily" / "today.md")
    monkeypatch.setattr(
        reports_service,
        "generate_daily_report",
        lambda *args: report_path,
    )
    monkeypatch.setattr(report_finalization, 'sync_managed_report', lambda *_a: 'D:/Notes/today.md')

    result = execute_report_job(
        ReportJob(
            kind="quick",
            db_path="usage.db",
            reports_dir=str(tmp_path),
            obsidian_path="D:/Notes",
        )
    )

    assert result == {
        "kind": "quick",
        "generated_paths": [report_path],
        "synced_path": "D:/Notes/today.md",
    }


def test_hourly_daily_report_job_syncs_latest_report(tmp_path, monkeypatch):
    from daylens.services import report_finalization, reports_service
    from daylens.services.reports_service import ReportJob, execute_report_job

    report_path = str(tmp_path / "daily" / "today.md")
    synced = []
    monkeypatch.setattr(
        reports_service,
        "auto_generate_daily_report",
        lambda *_args: report_path,
    )
    monkeypatch.setattr(
        report_finalization,
        "sync_managed_report",
        lambda path, destination, _reports_dir: synced.append((path, destination)),
    )

    result = execute_report_job(
        ReportJob(
            kind="daily",
            db_path="usage.db",
            reports_dir=str(tmp_path),
            obsidian_path="D:/Notes",
        )
    )

    assert result == {
        "kind": "daily",
        "generated_paths": [report_path],
    }
    assert synced == [(report_path, "D:/Notes")]


def test_backfill_report_job_returns_reconciliation_summary(
    tmp_path,
    monkeypatch,
):
    from daylens.services import reports_service
    from daylens.services.reports_service import ReportJob, execute_report_job

    summary = {
        "generated_count": 2,
        "failure_count": 0,
        "generated_paths": ["one.md", "two.md"],
    }
    monkeypatch.setattr(
        reports_service,
        "backfill_missing_daily_reports",
        lambda *_args: summary,
    )

    result = execute_report_job(
        ReportJob(
            kind="backfill",
            db_path="usage.db",
            reports_dir=str(tmp_path),
            obsidian_path="D:/Notes",
        )
    )

    assert result == {
        "kind": "backfill",
        "summary": summary,
    }
