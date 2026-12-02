"""Export usage data to CSV and evidence-based report-v2 Markdown."""

import os
import csv
import io
import logging
import shutil
import tempfile
import unicodedata
from pathlib import Path
from . import database
from .services.trusted_metrics_service import assess_range
from .services.report_archive import daily_report_path, month_dates, week_dates
from .services.report_sections import atomic_write_report_text as _atomic_write_text
from .utils import (
    fmt_seconds,
    normalize_category_display_name,
)


LOGGER = logging.getLogger(__name__)
_TRUST_LEVEL_LABELS = {
    "high": "高",
    "medium": "中",
    "low": "低",
}
_TRUST_ASSESSMENT_ERROR = "可信度计算异常"


def _safe_attention_counter(value) -> int:
    """Return a display-safe persisted attention counter without deriving it."""
    return value if type(value) is int and value >= 0 else 0


def _daily_attention_fields(totals: dict, date_str: str) -> dict[str, object]:
    """Build local-only attention and trust fields for one daily export."""
    engaged_seconds = _safe_attention_counter(totals.get("engaged_seconds"))
    passive_seconds = _safe_attention_counter(totals.get("passive_seconds"))
    try:
        assessment = assess_range(totals, [date_str])
        if not isinstance(assessment, dict):
            raise TypeError("invalid trust assessment")
        level = str(assessment.get("level", ""))
        if level not in _TRUST_LEVEL_LABELS:
            raise ValueError("invalid trust level")
        raw_reasons = assessment.get("reasons", [])
        if not isinstance(raw_reasons, (list, tuple)):
            raise TypeError("invalid trust reasons")
        reason = next(
            (
                value
                for value in raw_reasons
                if type(value) is str and value.strip()
            ),
            "",
        )
    except Exception:
        LOGGER.exception("Failed to assess daily report trust")
        level = "low"
        reason = _TRUST_ASSESSMENT_ERROR
    return {
        "engaged_seconds": engaged_seconds,
        "passive_seconds": passive_seconds,
        "trust_level": _TRUST_LEVEL_LABELS[level],
        "trust_reason": reason,
    }


def _sanitize_csv_cell(value):
    """Neutralize formulas and record-breaking characters in text cells."""
    if value is None or isinstance(value, (int, float)):
        return value
    sanitized: list[str] = []
    for character in str(value):
        category = unicodedata.category(character)
        if character in "\r\n\t" or category in {"Zl", "Zp"}:
            sanitized.append(" ")
        elif category not in {"Cc", "Cf"}:
            sanitized.append(character)
    result = "".join(sanitized)
    if result.lstrip().startswith(("=", "+", "-", "@")):
        result = "'" + result
    return result


def _write_csv_row(writer, values) -> None:
    writer.writerow([_sanitize_csv_cell(value) for value in values])


def export_csv(db_path, date_str, output_dir):
    stats = database.query_date_stats(db_path, date_str)
    filepath = daily_report_path(output_dir, date_str).replace(".md", ".csv")
    totals = stats["totals"]
    attention = _daily_attention_fields(totals, date_str)
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)

    _write_csv_row(writer, [
        "日期",
        "总有效时长(秒)",
        "总空闲时长(秒)",
        "总采样数",
        "参与时长(秒)",
        "被动媒体时长(秒)",
        "数据可信度",
        "可信度原因",
    ])
    _write_csv_row(writer, [
        date_str,
        totals.get("effective_seconds", 0),
        totals.get("idle_seconds", 0),
        totals.get("total_samples", 0),
        attention["engaged_seconds"],
        attention["passive_seconds"],
        attention["trust_level"],
        attention["trust_reason"],
    ])
    _write_csv_row(writer, [])

    _write_csv_row(writer, ["分类统计"])
    _write_csv_row(writer, ["分类Key", "分类名称", "有效时长(秒)", "空闲时长(秒)", "总时长(秒)"])
    for cat in stats["by_category"]:
        _write_csv_row(writer, [
            cat["category_key"],
            cat["category_name"],
            cat["effective_seconds"],
            cat["idle_seconds"],
            cat["total_seconds"],
        ])
    _write_csv_row(writer, [])

    _write_csv_row(writer, ["软件详情"])
    _write_csv_row(writer, ["进程名", "窗口标题", "有效时长(秒)"])
    for app in stats["by_app_detail"]:
        _write_csv_row(writer, [
            app["process_name"],
            app["window_title"],
            app["effective_seconds"],
        ])

    _atomic_write_text(filepath, "\ufeff" + buffer.getvalue())

    return filepath


def _export_v2(db_path, kind, dates, filepath, *, preserve_from=None, output_dir=None, expected_native=None):
    from .services.report_v2_service import build_context
    from .services.report_v2_renderer import render_report
    model = build_context(db_path, kind, dates)
    if kind == 'daily':
        model['attention'] = _daily_attention_fields(model['stats']['totals'], dates[0])
    content = render_report(model)
    from .services.report_sections import REPORT_WRITE_LOCK, preserve_summary, report_digest
    from .services.report_freshness_service import annotate_summary_freshness
    def write_report(target, native_digest):
        report = preserve_summary(preserve_from or filepath, content)
        report = annotate_summary_freshness(db_path, report)
        if native_digest is not None and report_digest(target, native_only=True) != native_digest:
            raise OSError("原稿已更新，请重新生成，已保留原文件")
        _atomic_write_text(str(target), report)

    if output_dir is not None and Path(output_dir).name == kind:
        from .services.report_sections import publish_generated_report

        return publish_generated_report(Path(output_dir).parent, kind, filepath, write_report)
    with REPORT_WRITE_LOCK:
        # Revalidate preserved evidence only on a requested native generation;
        # selection/opening never rewrites old reports or regenerates AI.
        write_report(filepath, expected_native)
    return filepath


def export_markdown(db_path, date_str, output_dir):
    """Generate a local report-v2 daily Markdown document."""
    return _export_v2(db_path, "daily", [date_str], daily_report_path(output_dir, date_str), output_dir=output_dir)


def sync_to_obsidian(filepath, obsidian_output_path, *, strict=False, expected_destination=None):
    """Atomically refresh one calendar-organized report in the vault."""
    if not obsidian_output_path:
        return
    temporary = None
    try:
        from .services.report_archive import obsidian_publication_lock, obsidian_report_destination
        from .services.report_sections import REPORT_WRITE_LOCK, is_report_candidate, report_digest, report_file_identity
        source = Path(filepath)
        if is_report_candidate(source):
            return None
        if not source.is_file():
            if strict:
                raise FileNotFoundError(f"报告文件不存在：{filepath}")
            return None
        identity = report_file_identity(source)
        destination = obsidian_report_destination(os.path.basename(filepath), obsidian_output_path)
        if source.resolve() == destination.resolve():
            return str(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix='.daylens-sync-', dir=str(destination.parent))
        os.close(fd)
        shutil.copy2(filepath, temporary)
        # A slower copy of the old native file must not replace a newer vault
        # copy. Coordinate this final identity check with native publication;
        # the potentially slow copy itself does not hold the report lock.
        with obsidian_publication_lock(destination), REPORT_WRITE_LOCK:
            if report_file_identity(source) != identity:
                raise OSError("报告已更新，请重新同步")
            if expected_destination is not None:
                if report_digest(destination) not in {expected_destination, report_digest(source)}:
                    raise OSError("归档已有改动，已保留原文件")
            os.replace(temporary, destination)
        return str(destination)
    except Exception as e:
        if strict:
            raise
        print(f"[WARN] Obsidian 同步失败: {e}")
        return None
    finally:
        if temporary:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            except OSError:
                LOGGER.warning("Could not clean up a temporary Obsidian copy")



def export_weekly_report(db_path, year, week_number, output_dir):
    """Generate the weekly report from the same mixed-history snapshot."""
    dates = week_dates(year, week_number)
    path = os.path.join(output_dir, f"{dates[0]}_{dates[-1]}_weekly.md")
    return _export_v2(db_path, "weekly", dates, path, output_dir=output_dir)


def export_monthly_report(db_path, year, month, output_dir):
    """Generate the monthly report without AI or changes to recorded seconds."""
    path = os.path.join(output_dir, f"{year}-{month:02d}_monthly.md")
    return _export_v2(db_path, "monthly", month_dates(year, month), path, output_dir=output_dir)
