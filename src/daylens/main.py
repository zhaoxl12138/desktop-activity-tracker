#!/usr/bin/env python3
"""DayLens - CLI + GUI entry point."""

from __future__ import annotations

import os
import sys

if __package__ is None or __package__ == "":
    _parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _parent not in sys.path:
        sys.path.insert(0, _parent)
    from daylens import database, reporter
    from daylens.cli import build_parser
    from daylens.console import configure_console_encoding
    from daylens.runtime import load_config, resolve_config_path, resolve_reports_dir
    from daylens.services.command_handlers import (
        handle_export,
        handle_monthly,
        handle_report,
        handle_start,
        handle_today,
        handle_weekly,
    )
    from daylens.services.gui_bootstrap import launch_gui
else:
    from . import database, reporter
    from .cli import build_parser
    from .console import configure_console_encoding
    from .runtime import load_config, resolve_config_path, resolve_reports_dir
    from .services.command_handlers import (
        handle_export,
        handle_monthly,
        handle_report,
        handle_start,
        handle_today,
        handle_weekly,
    )
    from .services.gui_bootstrap import launch_gui

configure_console_encoding()


def _run_qt_smoke() -> bool:
    """Exercise the bundled Qt DLLs and platform plugin without app data."""
    from PySide6.QtGui import QPixmap
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    pixmap = QPixmap(1, 1)
    app.processEvents()
    from daylens.services.reliability_smoke import run_correction_smoke
    return not pixmap.isNull() and run_correction_smoke(app)


def main():
    from daylens.services.watchdog_service import WATCHDOG_ARGUMENT, run_watchdog

    if len(sys.argv) == 4 and sys.argv[1] == WATCHDOG_ARGUMENT:
        run_watchdog(int(sys.argv[2]), int(sys.argv[3]))
        return

    parser = build_parser()
    args = parser.parse_args()

    if args.command is None or args.command == "gui":
        launch_gui()
        return

    config_path = resolve_config_path()
    config = load_config(config_path)
    from daylens.app_paths import AppPaths
    paths = AppPaths.from_database(database.get_db_path(config))

    if args.command == 'maintenance-exit':
        from daylens.services.maintenance_control import request_exit_and_wait
        request_exit_and_wait(paths.database.parent)
        return

    if args.command == "start":
        handle_start(config, config_path)
    elif args.command == "today":
        handle_today(config)
    elif args.command == "report":
        handle_report(config, args)
    elif args.command == "export":
        handle_export(config, args, str(paths.reports_dir))
    elif args.command == "weekly":
        handle_weekly(config, args, str(paths.reports_dir))
    elif args.command == "monthly":
        handle_monthly(config, args, str(paths.reports_dir))


if __name__ == "__main__":
    if os.environ.get("DAYLENS_CREDENTIAL_SMOKE") == "1":
        from uuid import uuid4
        from daylens.services import intelligence_credentials as credentials

        # Separate process, unique disposable target; never touch the user's key.
        credentials.TARGET = 'DayLens/Diagnostics/' + str(uuid4())
        try:
            credentials.save_key('diagnostic-only')
            value = credentials.read_key()
            result = 0 if value == 'diagnostic-only' else (21 if value is None else 22)
            credentials.delete_key()
            if credentials.read_key() is not None:
                result = 23
        finally:
            credentials.delete_key()
        raise SystemExit(result)
    if os.environ.get("DAYLENS_QT_SMOKE") == "1":
        raise SystemExit(0 if _run_qt_smoke() else 1)
    main()
