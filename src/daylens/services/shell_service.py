"""Shell-level helpers for top bar, tray tooltip, and quick reports."""

from __future__ import annotations

import os
from datetime import datetime

from .. import database, exporter
from ..utils import fmt_seconds
from .dashboard_service import category_seconds


def load_shell_summary(db_path: str, stats: dict | None = None) -> dict[str, int]:
    stats = stats or database.query_date_stats(db_path, datetime.now().strftime("%Y-%m-%d"))
    totals = stats.get("totals", {})
    category_totals = category_seconds(stats)
    return {
        "effective_seconds": int(totals.get("effective_seconds", 0) or 0),
        "work_seconds": int(category_totals["work"]),
        "entertainment_seconds": int(category_totals["entertainment"]),
        "social_seconds": int(category_totals["social"]),
    }


def generate_daily_report(db_path: str, reports_dir: str, obsidian_path: str = "") -> tuple[str, str | None]:
    os.makedirs(reports_dir, exist_ok=True)
    today = datetime.now().strftime("%Y-%m-%d")
    report_path = exporter.export_markdown(db_path, today, reports_dir)
    synced_path = None
    if obsidian_path:
        synced_path = exporter.sync_to_obsidian(report_path, obsidian_path)
    return report_path, synced_path


RECORDING_STATUS_LABELS = {
    "starting": "正在启动记录",
    "recovering": "正在恢复记录",
    "running": "记录中",
    "paused": "已暂停",
    "delayed": "正在保存",
    "sample_delayed": "采样中断",
    "degraded": "记录待恢复",
    "stopped": "记录已停止",
    "fatal": "记录异常",
}


def build_tray_tooltip(db_path: str, paused: bool, *, recording_status: str = "") -> str:
    summary = load_shell_summary(db_path)
    if paused and recording_status not in {"fatal", "stopped"}:
        recording_status = "paused"
    status = RECORDING_STATUS_LABELS.get(recording_status, "记录中")
    return (
        "DayLens\n"
        f"有效时间: {fmt_seconds(summary['effective_seconds'])}\n"
        f"工作学习: {fmt_seconds(summary['work_seconds'])}\n"
        f"娱乐休闲: {fmt_seconds(summary['entertainment_seconds'])}\n"
        f"状态: {status}"
    )
