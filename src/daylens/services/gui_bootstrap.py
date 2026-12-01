"""GUI bootstrap helpers split from the legacy main entrypoint."""

from __future__ import annotations

import os
import logging
import sys

from .. import get_app_root
from ..runtime import ensure_report_subdirs, load_config, resolve_config_path
from .bootstrap_runtime_service import (
    load_bootstrap_state,
    prepare_runtime_config,
    resolve_runtime_paths,
    refresh_custom_rules,
    shutdown_runtime_state,
)
from .rules_service import save_scanned_rules
from .gui_shutdown_service import (
    WorkerShutdownResult,
    stop_recording_worker_safely,
)
from .instance_lock import acquire_recording_lock
from .recording_preference import RecordingPreference
from .settings_service import finish_database_switch
from .logging_service import (
    configure_app_logging,
    install_native_fault_handler,
    install_qt_message_handler,
    install_thread_exception_handler,
    start_runtime_diagnostics,
)
from .watchdog_service import RECOVERY_ATTEMPTS_ENV, Watchdog


DUPLICATE_INSTANCE_MESSAGE = "程序已在运行中，请查看系统托盘图标。"
LOGGER = logging.getLogger(__name__)


def auto_scan_and_save_rules(config: dict, db_path: str) -> None:
    try:
        from daylens.app_scanner import _scan_registry_uninstall, classify_scanned_apps

        apps = _scan_registry_uninstall()
        classified = classify_scanned_apps(apps)
    except Exception:
        return

    saved_count = save_scanned_rules(db_path, config, classified)
    if saved_count:
        print(f"[INFO] 首次运行，已自动分类 {saved_count} 个应用")


def _activate_existing_window() -> None:
    """Surface an existing DayLens window without forcing a focus flash."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.FindWindowW.restype = wintypes.HWND
    hwnd = user32.FindWindowW(None, "DayLens")
    if hwnd:
        visible = bool(user32.IsWindowVisible(hwnd))
        minimized = bool(user32.IsIconic(hwnd))
        if minimized or not visible:
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
        elif user32.GetForegroundWindow() != hwnd:
            user32.BringWindowToTop(hwnd)
    else:
        user32.MessageBoxW(0, DUPLICATE_INSTANCE_MESSAGE, "DayLens", 0x40)


def ensure_single_instance(*, quiet: bool = False) -> tuple[bool, object | None]:
    acquired, lock = acquire_recording_lock()
    if not acquired:
        if not quiet:
            _activate_existing_window()
        return False, None
    return True, lock


def shutdown_gui_runtime(worker: object | None) -> WorkerShutdownResult:
    """Close shared runtime state only after the recording thread is done."""

    result = stop_recording_worker_safely(worker)
    if result.completed:
        shutdown_runtime_state()
    return result


def launch_gui() -> None:
    recovery_attempts = os.environ.pop(RECOVERY_ATTEMPTS_ENV, "")
    is_first, _mutex = ensure_single_instance(quiet=bool(recovery_attempts))
    if not is_first:
        sys.exit(0)

    config_path = resolve_config_path()
    config = load_config(config_path)
    from ..database import get_db_path

    try:
        paths = resolve_runtime_paths(config)
        config, db_path = prepare_runtime_config(config)
    except Exception:
        if not finish_database_switch(get_db_path(config), rollback=True):
            raise
        config = load_config(config_path)
        paths = resolve_runtime_paths(config)
        config, db_path = prepare_runtime_config(config)
    log_path = configure_app_logging(db_path)
    diagnostics = start_runtime_diagnostics(db_path)
    install_thread_exception_handler()
    install_native_fault_handler(db_path)
    LOGGER.info("DayLens GUI starting; database=%s log=%s", db_path, log_path)
    if recovery_attempts:
        LOGGER.warning("DayLens was restarted by the watchdog after an unexpected exit")
    watchdog = Watchdog(recovery_attempts)
    watchdog.configure(config.get("watchdog_enabled") is True)

    from PySide6.QtGui import QFont
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    install_qt_message_handler()

    from ..gui.main_window import MainWindow
    from ..gui.tray_manager import TrayManager
    from ..gui.worker import RecordingWorker

    # Resolve reports_dir from the persistent data directory (alongside DB)
    reports_dir = str(paths.reports_dir)
    ensure_report_subdirs(reports_dir)

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setFont(QFont("Microsoft YaHei", 10))
    heartbeat_timer = QTimer(app)
    heartbeat_timer.setInterval(60_000)
    heartbeat_timer.timeout.connect(diagnostics.heartbeat)
    heartbeat_timer.start()
    app.aboutToQuit.connect(lambda: diagnostics.heartbeat("event_loop_exiting"))

    settings, existing_rules = load_bootstrap_state(db_path)
    if settings.get("wizard_completed") != "true":
        if not existing_rules:
            auto_scan_and_save_rules(config, db_path)
            refresh_custom_rules(config, db_path)
        from ..gui.wizard import SetupWizard

        wizard = SetupWizard(config_path, db_path)
        wizard.exec()
        refresh_custom_rules(config, db_path)

    worker = RecordingWorker(config_path, db_path, config, paths=paths,
                             recording_preference=RecordingPreference())
    worker.start()

    tray = TrayManager(app, db_path, config, reports_dir)
    window = MainWindow(get_app_root(), config, db_path, config_path, reports_dir, worker)
    window.tray = tray
    tray.set_main_window(window)
    recording_ready = False

    def mark_recording_ready() -> None:
        nonlocal recording_ready
        health = window.worker.health
        paused_ready = health.ready and health.status == "paused"
        sampled = health.last_sample_at is not None and health.status == "running"
        if not recording_ready and (paused_ready or sampled):
            recording_ready = True
            diagnostics.heartbeat("recording_paused" if paused_ready else "recording_ready")
            try:
                finish_database_switch(db_path)
            except OSError:
                LOGGER.exception("Unable to clear the database switch marker")
            ready_timer.stop()
        elif health.status == "fatal" and not window.worker.isRunning():
            try:
                if finish_database_switch(db_path, rollback=True):
                    window._restart_app()
            except OSError:
                LOGGER.exception("Unable to restore the previous database setting")
            ready_timer.stop()

    ready_timer = QTimer(app)
    ready_timer.timeout.connect(mark_recording_ready)
    ready_timer.start(500)

    def refresh_watchdog() -> None:
        watchdog.configure(window.config.get("watchdog_enabled") is True)

    window.pages["settings"].config_saved.connect(
        lambda saved: watchdog.configure(saved.get("watchdog_enabled") is True)
    )
    heartbeat_timer.timeout.connect(refresh_watchdog)
    if recovery_attempts and tray.tray is not None:
        tray.tray.showMessage("DayLens", "DayLens 已在异常退出后自动重启。")
    else:
        window.show()

    while True:
        exit_code = app.exec()
        diagnostics.heartbeat("shutdown_requested")
        shutdown_result = shutdown_gui_runtime(window.worker)
        if shutdown_result.completed:
            LOGGER.info("DayLens GUI stopped cleanly; exit_code=%s", exit_code)
            diagnostics.mark_clean_shutdown(exit_code=exit_code)
            watchdog.stop()
            break
        LOGGER.error("GUI shutdown incomplete: %s", shutdown_result.message)
        diagnostics.heartbeat("shutdown_incomplete")
        print(f"[Shutdown] {shutdown_result.message}", file=sys.stderr)
        window.show()
    sys.exit(exit_code)
