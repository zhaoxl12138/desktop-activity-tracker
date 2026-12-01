from __future__ import annotations

import os
import time
from datetime import date, timedelta
from pathlib import Path

import pytest
from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFileDialog,
    QMessageBox,
    QTableWidget,
)

from daylens.gui.pages.reports import ReportsPage
from daylens.services import reports_service


def _app() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def _create_report(reports_dir: Path, subdir: str, filename: str, content: str = "# 报告") -> Path:
    path = reports_dir / subdir / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _create_report_series(reports_dir: Path, subdir: str, count: int) -> None:
    start = date(2026, 1, 1)
    for offset in range(count):
        date_str = (start + timedelta(days=offset)).isoformat()
        _create_report(
            reports_dir,
            subdir,
            f"{date_str[:4]}/{date_str[:7]}/{date_str}.md",
        )


def _select_rows(table: QTableWidget, rows: list[int]) -> None:
    selection_model = table.selectionModel()
    for row in rows:
        index = table.model().index(row, 0)
        selection_model.select(
            index,
            QItemSelectionModel.Select | QItemSelectionModel.Rows,
        )


def _wait_for_sync(app, page):
    deadline = time.monotonic() + 3
    while page._sync_in_progress and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.005)
    assert not page._sync_in_progress


def test_sync_copy_failure_is_not_reported_as_success(tmp_path, monkeypatch):
    from daylens import exporter
    app = _app()
    reports = tmp_path / "reports"
    _create_report(reports, "daily", "2026-10-28.md")
    page = ReportsPage(str(tmp_path / "usage.db"), str(reports), str(tmp_path / "vault"))
    page.activate()
    page.tab_daily.selectRow(0)
    def fail(*_a, **_k):
        raise PermissionError("destination unavailable")
    with monkeypatch.context() as patch:
        patch.setattr(exporter.shutil, "copy2", fail)
        page._sync_selected()
        _wait_for_sync(app, page)
    assert page.tab_daily.item(0, 4).text() == "同步失败"
    assert page.btn_sync_selected.text() == "重试同步"
    page.btn_sync_selected.click()
    _wait_for_sync(app, page)
    assert page.tab_daily.item(0, 4).text() == "已同步"
    page.close()
    app.processEvents()


def test_cached_tab_restores_selected_report_actions(tmp_path):
    app = _app()
    reports = tmp_path / "reports"
    _create_report(reports, "daily", "2026-10-28.md")
    _create_report(reports, "weekly", "2026-W44.md")
    page = ReportsPage(str(tmp_path / "usage.db"), str(reports))
    page.activate()
    page.tab_daily.selectRow(0)
    page.tabs.setCurrentIndex(1)
    page.tabs.setCurrentIndex(0)
    assert len(page.tab_daily.selectionModel().selectedRows()) == 1
    assert page.selected_report is not None
    assert page.btn_open.isEnabled() and page.btn_download.isEnabled()
    page.close()
    app.processEvents()


def test_reactivation_refreshes_a_stale_report_listing(tmp_path):
    import time
    app = _app()
    reports = tmp_path / "reports"
    _create_report(reports, "daily", "2026-10-28.md")
    page = ReportsPage(str(tmp_path / "usage.db"), str(reports))
    page.activate()
    page.deactivate()
    page._report_loaded_at["daily"] = time.monotonic() - 61
    _create_report(reports, "daily", "2026-10-29.md")
    page.activate()
    assert page.tab_daily.rowCount() == 2
    page.close()
    app.processEvents()


def test_generation_feedback_distinguishes_sync_failure_from_native_failure(tmp_path, monkeypatch):
    import time
    from daylens import exporter
    app = _app()
    reports = tmp_path / "reports"
    page = ReportsPage(str(tmp_path / "usage.db"), str(reports), str(tmp_path / "vault"))
    def fail(*_a, **_k):
        raise PermissionError("vault denied")
    monkeypatch.setattr(exporter.shutil, "copy2", fail)
    page._generate(lambda *_a: str(_create_report(reports, "daily", "2026-10-28.md")), "日报")
    deadline = time.monotonic() + 3
    while page._generation_jobs and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.005)
    assert "已生成，同步失败" in page.automation_status.text()
    assert page.selected_report is not None
    page.close()
    app.processEvents()


def test_reports_page_starts_with_disabled_selection_actions(tmp_path: Path):
    reports_dir = tmp_path / "reports"
    _create_report(reports_dir, "daily", "2026-06-24.md")

    app = _app()
    page = ReportsPage(str(tmp_path / "usage.db"), str(reports_dir))
    page.resize(1200, 680)
    page.show()
    app.processEvents()

    assert page.selected_report is None
    assert not page.btn_download.isEnabled()
    assert not page.btn_open.isEnabled()
    assert not page.btn_sync_selected.isEnabled()
    assert "选择一份报告" in page.detail_title.text()


def test_reports_page_paginates_all_report_types_and_restores_each_page(
    tmp_path: Path,
):
    reports_dir = tmp_path / "reports"
    _create_report_series(reports_dir, "daily", 142)
    _create_report_series(reports_dir, "weekly", 52)
    _create_report_series(reports_dir, "monthly", 2)

    app = _app()
    page = ReportsPage(str(tmp_path / "usage.db"), str(reports_dir))
    page.show()
    app.processEvents()

    assert page.tab_daily.rowCount() == 50
    assert page.tabs.tabText(0) == "日报  142"
    assert page.page_status.text() == "第 1 / 3 页 · 共 142 份"
    assert not page.btn_previous_page.isEnabled()
    assert page.btn_next_page.isEnabled()

    page.btn_next_page.click()
    page.btn_next_page.click()
    app.processEvents()
    assert page.tab_daily.rowCount() == 42
    assert page.page_status.text() == "第 3 / 3 页 · 共 142 份"
    assert page.btn_previous_page.isEnabled()
    assert not page.btn_next_page.isEnabled()

    page.tabs.setCurrentWidget(page.tab_weekly)
    app.processEvents()
    assert page.tab_weekly.rowCount() == 50
    assert page.tabs.tabText(1) == "周报  52"
    assert page.page_status.text() == "第 1 / 2 页 · 共 52 份"

    page.tabs.setCurrentWidget(page.tab_daily)
    app.processEvents()
    assert page.tab_daily.rowCount() == 42
    assert page.page_status.text() == "第 3 / 3 页 · 共 142 份"


def test_reports_page_loads_rows_only_for_visible_tab(tmp_path: Path, monkeypatch):
    app = _app()
    calls = []

    def load_page(_root, subdir, *, page, page_size):
        calls.append((subdir, page, page_size))
        return reports_service.ReportPage([], 0, 1, 1, page_size)

    monkeypatch.setattr(reports_service, "list_report_page", load_page)
    page = ReportsPage(str(tmp_path / "usage.db"), str(tmp_path / "reports"))

    page.activate()
    assert calls == [("daily", 1, 50)]

    page.tabs.setCurrentWidget(page.tab_weekly)
    app.processEvents()
    assert calls == [("daily", 1, 50), ("weekly", 1, 50)]
    page.deactivate()


def test_report_page_change_clears_selection_and_refresh_clamps_removed_page(
    tmp_path: Path,
):
    reports_dir = tmp_path / "reports"
    _create_report_series(reports_dir, "daily", 101)
    app = _app()
    page = ReportsPage(str(tmp_path / "usage.db"), str(reports_dir))
    page.show()
    app.processEvents()

    page.tab_daily.selectRow(0)
    app.processEvents()
    assert page.selected_report is not None

    page.btn_next_page.click()
    page.btn_next_page.click()
    app.processEvents()
    assert page.selected_report is None
    assert page.tab_daily.rowCount() == 1

    report_files = sorted((reports_dir / "daily").rglob("*.md"))
    for path in report_files[:60]:
        path.unlink()
    page.refresh()
    app.processEvents()

    assert page.page_status.text() == "第 1 / 1 页 · 共 41 份"
    assert page.tab_daily.rowCount() == 41
    assert not page.btn_previous_page.isEnabled()
    assert not page.btn_next_page.isEnabled()


def test_selecting_report_updates_detail_panel_and_actions(tmp_path: Path):
    reports_dir = tmp_path / "reports"
    report_path = _create_report(reports_dir, "daily", "2026-06-24.md")

    app = _app()
    page = ReportsPage(str(tmp_path / "usage.db"), str(reports_dir))
    page.resize(1200, 680)
    page.show()
    app.processEvents()

    page.tab_daily.selectRow(0)
    app.processEvents()

    assert page.selected_report is not None
    assert page.selected_report["file_path"] == str(report_path)
    assert page.detail_title.text() == "2026-06-24"
    assert "日报" in page.detail_meta.text()
    assert page.btn_download.isEnabled()
    assert page.btn_open.isEnabled()
    assert page.btn_sync_selected.isEnabled()


def test_report_center_restores_list_and_small_detail_sidebar(tmp_path):
    root=tmp_path/'reports'
    _create_report(root,'daily','2026-10-20.md','# 标题\n## 关键发现\n本地预览内容')
    app=_app()
    page=ReportsPage(str(tmp_path/'usage.db'),str(root))
    page.resize(1400,680)
    page.show()
    app.processEvents()
    page.tab_daily.selectRow(0)
    app.processEvents()
    assert not hasattr(page,'preview')
    assert not hasattr(page,'btn_show_preview')
    assert page.detail_panel.isVisible()
    assert page.list_panel.isVisible()
    assert page.detail_panel.width() < page.list_panel.width()
    assert page.btn_download.y() < page.btn_open.y() < page.btn_sync_selected.y()
    page.close()


def test_manual_report_generation_runs_off_gui_thread(tmp_path,monkeypatch):
    import threading
    import time
    app=_app()
    monkeypatch.setattr(QMessageBox,'information',lambda *_a,**_k:None)
    page=ReportsPage(str(tmp_path/'usage.db'),str(tmp_path/'reports'))
    original_thread=threading.get_ident()
    calls=[]
    release=threading.Event()
    def generate(*_args):
        calls.append(threading.get_ident())
        release.wait(2)
        result=tmp_path/'reports'/'daily'/'2026-10-20.md'
        result.parent.mkdir(parents=True,exist_ok=True)
        result.write_text('# 后台生成',encoding='utf-8')
        return str(result)
    page._generate(generate,'日报')
    assert hasattr(page,'background_tasks')
    release.set()
    deadline=time.monotonic()+3
    while page._generation_jobs and time.monotonic()<deadline:
        app.processEvents()
        time.sleep(.01)
    assert calls and calls[0]!=original_thread
    assert not page._generation_jobs
    assert '已生成' in page.automation_status.text()
    assert '预览' not in page.automation_status.text()
    page.close()


def test_narrow_report_center_keeps_list_and_actions_visible_after_selection(tmp_path):
    root=tmp_path/'reports'
    _create_report(root,'daily','2026-10-20.md')
    app=_app()
    page=ReportsPage(str(tmp_path/'usage.db'),str(root))
    page.resize(644,360)
    page.show()
    app.processEvents()
    page.tab_daily.selectRow(0)
    app.processEvents()
    assert page.width() <= 644 and page.height() <= 360
    assert page.list_panel.isVisible() and page.detail_panel.isVisible()
    for button in (page.btn_download,page.btn_open,page.btn_sync_selected):
        assert button.isVisible() and button.isEnabled()
    page.close()


def test_reenter_reports_keeps_selection_without_loading_preview(tmp_path, monkeypatch):
    from daylens.gui.widgets import report_preview
    def forbidden(*_args, **_kwargs):
        raise AssertionError('Report center must not construct a preview')
    monkeypatch.setattr(report_preview, 'ReportPreview', forbidden)
    root=tmp_path/'reports'
    _create_report(root,'daily','2026-10-20.md','# 返回页面恢复读取')
    app=_app()
    page=ReportsPage(str(tmp_path/'usage.db'),str(root))
    page.show(); app.processEvents()
    page.tab_daily.selectRow(0)
    page.deactivate()
    page.activate()
    app.processEvents()
    assert page.selected_report['filename'] == '2026-10-20.md'
    assert page.list_panel.isVisible()
    assert page.btn_open.isEnabled()
    page.close()


def test_switching_report_type_clears_previous_selection(tmp_path: Path):
    reports_dir = tmp_path / "reports"
    _create_report(reports_dir, "daily", "2026-06-24.md")
    _create_report(reports_dir, "weekly", "2026-06-22_2026-06-28_weekly.md")

    app = _app()
    page = ReportsPage(str(tmp_path / "usage.db"), str(reports_dir))
    page.show()
    app.processEvents()

    page.tab_daily.selectRow(0)
    app.processEvents()
    assert page.selected_report is not None

    page.tabs.setCurrentWidget(page.tab_weekly)
    app.processEvents()

    assert page.selected_report is None
    assert not page.btn_download.isEnabled()
    assert "选择一份报告" in page.detail_title.text()


def test_periodic_refresh_preserves_selected_report_when_list_is_unchanged(
    tmp_path: Path,
):
    reports_dir = tmp_path / "reports"
    report_path = _create_report(reports_dir, "daily", "2026-06-24.md")
    app = _app()
    page = ReportsPage(str(tmp_path / "usage.db"), str(reports_dir))
    page.show()
    app.processEvents()
    page.tab_daily.selectRow(0)
    app.processEvents()

    page.refresh()
    app.processEvents()

    assert page.selected_report is not None
    assert page.selected_report["file_path"] == str(report_path)
    assert page.tab_daily.selectionModel().selectedRows()


def test_report_refresh_detects_same_size_same_minute_replacement(tmp_path):
    root=tmp_path/'reports'
    path=_create_report(root,'daily','2026-10-20.md','# 初始内容')
    app=_app()
    page=ReportsPage(str(tmp_path/'usage.db'),str(root))
    page.show(); app.processEvents(); page.tab_daily.selectRow(0)
    previous_stamp=page.selected_report['modified_ns']
    path.write_text('# 更新内容',encoding='utf-8')
    os.utime(path,ns=(previous_stamp+1_000_000,previous_stamp+1_000_000))
    page.refresh()
    app.processEvents()
    assert page.selected_report['modified_ns'] > previous_stamp
    page.close()


def test_refresh_restores_selected_report_after_another_file_is_added(
    tmp_path: Path,
):
    reports_dir = tmp_path / "reports"
    selected = _create_report(reports_dir, "daily", "2026-06-24.md")
    app = _app()
    page = ReportsPage(str(tmp_path / "usage.db"), str(reports_dir))
    page.show()
    app.processEvents()
    page.tab_daily.selectRow(0)
    app.processEvents()

    _create_report(reports_dir, "daily", "2026-06-25.md")
    page.refresh()
    app.processEvents()

    assert page.selected_report is not None
    assert page.selected_report["file_path"] == str(selected)


def test_download_uses_selected_report_and_save_path(tmp_path: Path, monkeypatch):
    reports_dir = tmp_path / "reports"
    source = _create_report(reports_dir, "daily", "2026-06-24.md", "# 原始日报")
    destination = tmp_path / "downloaded" / "日报.md"
    calls = []

    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        lambda *args, **kwargs: (str(destination), "Markdown 文件 (*.md)"),
    )
    monkeypatch.setattr(
        reports_service,
        "download_report",
        lambda source_path, destination_path: calls.append((source_path, destination_path))
        or destination_path,
    )
    monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: None)

    app = _app()
    page = ReportsPage(str(tmp_path / "usage.db"), str(reports_dir))
    page.show()
    app.processEvents()
    page.tab_daily.selectRow(0)
    app.processEvents()

    page.btn_download.click()

    assert calls == [(str(source), str(destination))]


def test_double_click_and_sync_use_selected_report(tmp_path: Path, monkeypatch):
    from daylens.gui.pages import reports as page_module
    reports_dir = tmp_path / "reports"
    source = _create_report(reports_dir, "daily", "2026-06-24.md")
    opened = []
    synced = []

    monkeypatch.setattr(reports_service, "open_report", lambda path: opened.append(path))
    monkeypatch.setattr(
        page_module,
        "sync_managed_report",
        lambda path, obsidian_path, _reports_dir: synced.append((path, obsidian_path)),
    )
    monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: None)

    app = _app()
    page = ReportsPage(
        str(tmp_path / "usage.db"),
        str(reports_dir),
        str(tmp_path / "vault"),
    )
    page.show()
    app.processEvents()

    page.tab_daily.selectRow(0)
    app.processEvents()
    page.tab_daily.itemDoubleClicked.emit(page.tab_daily.item(0, 0))
    page.btn_sync_selected.click()
    _wait_for_sync(app, page)

    assert opened == [str(source)]
    assert synced == [(str(source), str(tmp_path / "vault"))]
    assert page.tab_daily.item(0, 0).data(Qt.UserRole)["file_path"] == str(source)


def test_report_center_opens_candidate_without_replacing_original(tmp_path, monkeypatch):
    root = tmp_path / "reports"
    original = _create_report(root, "daily", "2026-10-28.md", "# 手工编辑的原稿")
    candidate = _create_report(root, "finals-to-review/daily", "2026-10-28.md", "# 自动生成的终稿")
    opened = []
    monkeypatch.setattr(reports_service, "open_report", opened.append)
    app = _app()
    page = ReportsPage(str(tmp_path / "usage.db"), str(root))
    page.show()
    app.processEvents()
    page.tab_daily.selectRow(0)
    assert page.tab_daily.rowCount() == 1
    assert page.tab_daily.item(0, 4).text() == "待确认"
    assert not page.btn_sync_selected.isEnabled()
    page.btn_open_final.click()
    page.btn_open.click()
    assert opened == [str(candidate), str(original)]
    page.close()


def test_report_center_approval_saves_originals_and_archives_final(tmp_path, monkeypatch):
    root = tmp_path / "reports"
    obsidian = tmp_path / "daylog"
    name = "2026-10-28.md"
    original = _create_report(root, "daily", name, "# 原稿")
    archived = _create_report(obsidian, "2026/2026-10", name, "# 日志里的原稿")
    candidate = _create_report(root, "finals-to-review/daily", name, "# 自动生成的终稿")
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.Yes)
    app = _app()
    page = ReportsPage(str(tmp_path / "usage.db"), str(root), str(obsidian))
    page.show()
    app.processEvents()
    page.tab_daily.selectRow(0)
    page.btn_approve_final.click()
    _wait_for_sync(app, page)

    assert original.read_bytes() == archived.read_bytes() == candidate.read_bytes()
    history, = (root / "review-history").iterdir()
    assert (history / "original.md").read_text(encoding="utf-8") == "# 原稿"
    assert (history / "obsidian-original.md").read_text(encoding="utf-8") == "# 日志里的原稿"
    assert page.tab_daily.item(0, 4).text() == "已同步"
    page.close()


def test_report_approval_requires_a_fresh_candidate(tmp_path):
    from daylens.services.report_finalization import approve_report_candidate
    from daylens.services.report_sections import report_file_identity

    original = _create_report(tmp_path, "daily", "2026-10-28.md", "# 原稿")
    candidate = _create_report(tmp_path, "finals-to-review/daily", "2026-10-28.md", "# 终稿")
    reviewed = report_file_identity(candidate)
    candidate.write_text("# 新生成的终稿", encoding="utf-8")

    with pytest.raises(ValueError, match="终稿已更新"):
        approve_report_candidate(original, candidate, tmp_path, "", reviewed)

    assert original.read_text(encoding="utf-8") == "# 原稿"
    assert not (tmp_path / "review-history").exists()


def test_selecting_multiple_reports_updates_batch_state(tmp_path: Path):
    reports_dir = tmp_path / "reports"
    first = _create_report(reports_dir, "daily", "2026-06-24.md")
    second = _create_report(reports_dir, "daily", "2026-06-23.md")

    app = _app()
    page = ReportsPage(str(tmp_path / "usage.db"), str(reports_dir))
    page.show()
    app.processEvents()

    assert page.tab_daily.selectionMode() == QAbstractItemView.ExtendedSelection
    _select_rows(page.tab_daily, [0, 1])
    app.processEvents()

    selected_paths = {report["file_path"] for report in page.selected_reports}
    assert selected_paths == {str(first), str(second)}
    assert page.detail_title.text() == "已选择 2 份报告"
    assert page.btn_download.text() == "批量下载（2）"
    assert page.btn_download.isEnabled()
    assert not page.btn_open.isEnabled()
    assert not page.btn_sync_selected.isEnabled()


def test_batch_download_uses_selected_paths_and_target_directory(tmp_path: Path, monkeypatch):
    reports_dir = tmp_path / "reports"
    first = _create_report(reports_dir, "daily", "2026-06-24.md")
    second = _create_report(reports_dir, "daily", "2026-06-23.md")
    destination = tmp_path / "downloads"
    calls = []

    monkeypatch.setattr(
        QFileDialog,
        "getExistingDirectory",
        lambda *args, **kwargs: str(destination),
    )
    monkeypatch.setattr(
        reports_service,
        "download_reports",
        lambda source_paths, destination_dir: calls.append((source_paths, destination_dir))
        or {
            "success_count": 2,
            "renamed_count": 0,
            "failure_count": 0,
            "saved_paths": [],
            "failures": [],
            "destination_dir": destination_dir,
        },
    )
    monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: None)

    app = _app()
    page = ReportsPage(str(tmp_path / "usage.db"), str(reports_dir))
    page.show()
    app.processEvents()
    _select_rows(page.tab_daily, [0, 1])
    app.processEvents()

    page.btn_download.click()

    assert len(calls) == 1
    assert set(calls[0][0]) == {str(first), str(second)}
    assert calls[0][1] == str(destination)
