"""Report generation and file listing helpers for the GUI."""

from __future__ import annotations

import os
import shutil
import sqlite3
from pathlib import Path
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from .. import exporter


_REPORT_TYPE_NAMES = {
    "daily": "日报",
    "weekly": "周报",
    "monthly": "月报",
}

ReportJobKind = Literal["quick", "daily", "periodic", "backfill", "finalize"]


@dataclass(frozen=True)
class ReportJob:
    """Serializable inputs for one report task in the GUI worker queue."""

    kind: ReportJobKind
    db_path: str
    reports_dir: str
    obsidian_path: str = ""

    @property
    def key(self) -> str:
        return f"report:{self.kind}"


@dataclass(frozen=True)
class ReportPage:
    """One normalized page of local report metadata."""

    rows: list[dict]
    total_count: int
    page: int
    total_pages: int
    page_size: int


def _sync_generated_reports(paths, obsidian_path, reports_dir):
    from .report_finalization import sync_managed_report

    failures = []
    for path in paths:
        try:
            sync_managed_report(path, obsidian_path, reports_dir)
        except Exception as exc:
            failures.append({"path": path, "error": str(exc)})
    return {"sync_failures": failures} if failures else {}


def execute_report_job(job: ReportJob) -> dict[str, object]:
    """Execute a report job without touching GUI objects."""
    from .report_finalization import close_recorded_periods, may_refresh_draft, remember_draft

    if job.kind == "finalize":
        return close_recorded_periods(job.db_path, job.reports_dir, job.obsidian_path)
    if job.kind == "quick":
        report_path = generate_daily_report(job.db_path, job.reports_dir)
        remember_draft(job.reports_dir, report_path)
        result = {
            "kind": job.kind,
            "generated_paths": [report_path],
            "synced_path": None,
        }
        try:
            from .report_finalization import sync_managed_report

            result["synced_path"] = sync_managed_report(report_path, job.obsidian_path, job.reports_dir)
        except Exception as exc:
            result["sync_error"] = f"Obsidian 同步失败：{exc}"
        return result
    if job.kind == "daily":
        if not may_refresh_draft(job.reports_dir, today_report_path(job.reports_dir)):
            return {"kind": job.kind, "generated_paths": []}
        report_path = auto_generate_daily_report(
            job.db_path,
            job.reports_dir,
        )
        generated = [report_path] if report_path else []
        if report_path:
            remember_draft(job.reports_dir, report_path)
        return {
            "kind": job.kind,
            "generated_paths": generated,
            **_sync_generated_reports(generated, job.obsidian_path, job.reports_dir),
        }
    if job.kind == "periodic":
        from pathlib import Path
        from .intelligence_report_schedule import run_scheduled_reviews
        generated = list(auto_generate_current_reports(
            job.db_path,
            job.reports_dir,
        ))
        for path in generated:
            remember_draft(job.reports_dir, path)
        ai = run_scheduled_reviews(
            job.db_path, job.reports_dir,
            directory=Path(job.db_path).resolve().parent / 'intelligence',
        )
        generated = list(dict.fromkeys(generated + ai['generated_paths']))
        return {
            "kind": job.kind,
            "generated_paths": generated,
            **_sync_generated_reports(generated, job.obsidian_path, job.reports_dir),
        }
    if job.kind == "backfill":
        summary = backfill_missing_daily_reports(
            job.db_path,
            job.reports_dir,
            job.obsidian_path,
        )
        return {
            "kind": job.kind,
            "summary": summary,
        }
    raise ValueError(f"Unsupported report job kind: {job.kind}")


def _report_row(file_path: str, subdir: str) -> dict:
    filename = os.path.basename(file_path)
    label = filename.replace(".md", "").replace("_weekly", "").replace("_monthly", "")
    size_bytes = os.path.getsize(file_path)
    modified_ns = os.stat(file_path).st_mtime_ns
    size_kb = max(1, (size_bytes + 1023) // 1024)
    modified_text = datetime.fromtimestamp(os.path.getmtime(file_path)).strftime("%Y-%m-%d %H:%M")
    return {
        "label": label,
        "filename": filename,
        "size_text": f"{size_kb} KB",
        "file_path": os.path.abspath(file_path),
        "modified_text": modified_text,
        "modified_ns": modified_ns,
        "size_bytes": size_bytes,
        "report_type": _REPORT_TYPE_NAMES.get(subdir, "报告"),
    }


def _report_files(reports_dir: str, subdir: str) -> tuple[list[str], dict[str, str]]:
    directory = Path(reports_dir) / subdir
    candidates_dir = Path(reports_dir) / "finals-to-review" / subdir
    originals = [str(path) for path in directory.rglob("*.md") if path.is_file()]
    candidates = {path.name: str(path) for path in candidates_dir.glob("*.md") if path.is_file()}
    original_names = {Path(path).name for path in originals}
    orphan_finals = [path for name, path in candidates.items() if name not in original_names]
    return sorted(originals + orphan_finals, key=lambda path: (Path(path).name, path), reverse=True), candidates


def _set_report_status(row: dict, state: dict, candidate: str | None) -> None:
    from .report_finalization import report_digest
    from .report_sections import report_file_identity

    candidate_only = candidate and os.path.abspath(candidate) == row["file_path"]
    if candidate and (state.get("review") is not False or candidate_only):
        candidate = os.path.abspath(candidate)
        try:
            identity = report_file_identity(candidate)
        except OSError:
            identity = None
        if identity is not None:
            row.update(report_status="待确认", candidate_path=candidate, candidate_identity=identity)
            return
    if state.get("pending"):
        error = state.get("sync_error", "")
        row.update(report_status="同步失败" if error else "待同步", sync_error=error)
    else:
        try:
            synced = state.get("archived") and report_digest(row["file_path"]) == state["archived"]
        except OSError:
            synced = False
        row["report_status"] = "已同步" if synced else "待同步"
        if synced:
            row["archive_destination"] = state.get("archive_destination")


def list_report_page(
    reports_dir: str,
    subdir: str,
    *,
    page: int = 1,
    page_size: int = 50,
) -> ReportPage:
    """Return a bounded page while preserving access to every report file."""
    if page_size <= 0:
        raise ValueError("page_size must be positive")
    files, candidates = _report_files(reports_dir, subdir)
    total_count = len(files)
    total_pages = max(1, (total_count + page_size - 1) // page_size)
    current_page = min(max(1, int(page)), total_pages)
    start = (current_page - 1) * page_size
    rows = [
        _report_row(file_path, subdir)
        for file_path in files[start:start + page_size]
    ]
    from .report_finalization import report_status_entries

    entries = report_status_entries(reports_dir)
    for row in rows:
        name = row["filename"]
        _set_report_status(row, entries.get(name, {}), candidates.get(name))
    return ReportPage(
        rows=rows,
        total_count=total_count,
        page=current_page,
        total_pages=total_pages,
        page_size=page_size,
    )


def list_report_rows(reports_dir: str, subdir: str, limit: int = 50) -> list[dict]:
    """Compatibility adapter returning the first ``limit`` report rows."""
    return list_report_page(
        reports_dir,
        subdir,
        page=1,
        page_size=limit,
    ).rows


def count_reports(reports_dir: str, subdir: str) -> int:
    """Count report files without reading row metadata for hidden tabs."""
    files, _ = _report_files(reports_dir, subdir)
    return len(files)


def download_report(source_path: str, destination_path: str) -> str:
    source = os.path.abspath(source_path)
    destination = os.path.abspath(destination_path)
    if not os.path.isfile(source):
        raise FileNotFoundError(f"报告文件不存在：{source}")
    if os.path.normcase(source) == os.path.normcase(destination):
        return destination
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    shutil.copy2(source, destination)
    return destination


def download_reports(source_paths: list[str], destination_dir: str) -> dict:
    destination = os.path.abspath(destination_dir)
    os.makedirs(destination, exist_ok=True)
    saved_paths = []
    failures = []
    renamed_count = 0

    for source_path in source_paths:
        source = os.path.abspath(source_path)
        if not os.path.isfile(source):
            failures.append(
                {
                    "source_path": source_path,
                    "error": f"报告文件不存在：{source}",
                }
            )
            continue

        filename = os.path.basename(source)
        stem, extension = os.path.splitext(filename)
        target = os.path.join(destination, filename)
        suffix = 1
        while os.path.exists(target):
            target = os.path.join(destination, f"{stem} ({suffix}){extension}")
            suffix += 1
        if target != os.path.join(destination, filename):
            renamed_count += 1

        try:
            shutil.copy2(source, target)
            saved_paths.append(target)
        except Exception as exc:
            failures.append({"source_path": source_path, "error": str(exc)})

    return {
        "success_count": len(saved_paths),
        "renamed_count": renamed_count,
        "failure_count": len(failures),
        "saved_paths": saved_paths,
        "failures": failures,
        "destination_dir": destination,
    }


def open_report(file_path: str) -> None:
    path = os.path.abspath(file_path)
    if not os.path.exists(path):
        raise FileNotFoundError(f"报告文件不存在：{path}")
    os.startfile(path)


def generate_daily_report(db_path: str, reports_dir: str) -> str:
    today = datetime.now().strftime("%Y-%m-%d")
    return exporter.export_markdown(db_path, today, os.path.join(reports_dir, "daily"))


def auto_generate_daily_report(db_path: str, reports_dir: str) -> str | None:
    """Refresh today's daily report and return its path.

    The operation is intentionally idempotent: exporting again updates the
    same date file with the latest sessions, which makes it safe to run hourly.
    """
    try:
        return generate_daily_report(db_path, reports_dir)
    except Exception as exc:
        import sys
        print(f"[AutoReport] Daily generation failed: {exc}", file=sys.stderr)
        return None


def list_recorded_dates(db_path: str) -> list[str]:
    """Return every date represented by Session or legacy sample data."""
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(
            """
            SELECT date FROM activity_sessions WHERE date != ''
            UNION
            SELECT date FROM activity_logs WHERE date != ''
            ORDER BY date
            """
        ).fetchall()
        return [str(row[0]) for row in rows if row[0]]
    finally:
        conn.close()


def backfill_missing_daily_reports(
    db_path: str,
    reports_dir: str,
    obsidian_path: str = "",
    today_str: str | None = None,
) -> dict[str, object]:
    """Generate missing historical daily reports without overwriting files."""
    from .report_finalization import sync_managed_report

    today_str = today_str or datetime.now().strftime("%Y-%m-%d")
    daily_dir = os.path.join(reports_dir, "daily")
    generated_paths: list[str] = []
    failures: list[dict[str, str]] = []
    skipped_count = 0

    for date_str in list_recorded_dates(db_path):
        report_path = exporter.daily_report_path(daily_dir, date_str)
        if date_str >= today_str or os.path.isfile(report_path):
            skipped_count += 1
            continue
        try:
            generated_path = exporter.export_markdown(
                db_path,
                date_str,
                daily_dir,
            )
            generated_paths.append(generated_path)
            if obsidian_path:
                sync_managed_report(generated_path, obsidian_path, reports_dir)
        except Exception as exc:
            failures.append({"date": date_str, "error": str(exc)})

    return {
        "generated_count": len(generated_paths),
        "skipped_count": skipped_count,
        "failure_count": len(failures),
        "generated_paths": generated_paths,
        "failures": failures,
    }


def generate_weekly_report(db_path: str, reports_dir: str) -> str:
    today = date.today()
    iso_year, iso_week, _ = today.isocalendar()
    return exporter.export_weekly_report(db_path, iso_year, iso_week, os.path.join(reports_dir, "weekly"))


def generate_monthly_report(db_path: str, reports_dir: str) -> str:
    today = date.today()
    return exporter.export_monthly_report(db_path, today.year, today.month, os.path.join(reports_dir, "monthly"))


def sync_report_to_obsidian(filepath: str, obsidian_path: str) -> str | None:
    if not obsidian_path:
        return None
    return exporter.sync_to_obsidian(filepath, obsidian_path, strict=True)


def today_report_path(reports_dir: str) -> str:
    today = datetime.now().strftime("%Y-%m-%d")
    return exporter.daily_report_path(os.path.join(reports_dir, "daily"), today)


def weekly_report_path(reports_dir: str, year: int = None, week_number: int = None) -> str:
    """Return the file path for the weekly report (current or specified period)."""
    if year is None or week_number is None:
        today = date.today()
        year, week_number, _ = today.isocalendar()
    from ..exporter import _week_dates
    dates = _week_dates(year, week_number)
    return os.path.join(reports_dir, "weekly", f"{dates[0]}_{dates[-1]}_weekly.md")


def monthly_report_path(reports_dir: str, year: int = None, month: int = None) -> str:
    """Return the file path for the monthly report (current or specified period)."""
    if year is None or month is None:
        today = date.today()
        year = today.year
        month = today.month
    return os.path.join(reports_dir, "monthly", f"{year}-{month:02d}_monthly.md")


def weekly_report_exists(reports_dir: str) -> bool:
    """Check if the current period's weekly report file exists."""
    return os.path.exists(weekly_report_path(reports_dir))


def monthly_report_exists(reports_dir: str) -> bool:
    """Check if the current period's monthly report file exists."""
    return os.path.exists(monthly_report_path(reports_dir))


def should_generate_weekly(now: datetime | None = None) -> bool:
    """Check if it's time to auto-generate the weekly report (Sunday >= 23:00)."""
    now = now or datetime.now()
    return now.weekday() == 6 and now.hour >= 23


def should_generate_monthly(now: datetime | None = None) -> bool:
    """Check if it's time to auto-generate the monthly report (last day of month >= 23:00)."""
    import calendar
    now = now or datetime.now()
    last_day = calendar.monthrange(now.year, now.month)[1]
    return now.day == last_day and now.hour >= 23


def auto_generate_current_reports(
    db_path: str,
    reports_dir: str,
    *,
    now: datetime | None = None,
    force: bool = False,
) -> list[str]:
    """Generate gated weekly/monthly reports or force a manual refresh.

    Returns list of generated file paths.
    """
    now = now or datetime.now()
    generated = []

    iso_year, iso_week, _ = now.date().isocalendar()
    weekly_due = (
        force
        or (
            should_generate_weekly(now)
            and not os.path.exists(
                weekly_report_path(reports_dir, iso_year, iso_week)
            )
        )
    )
    if weekly_due:
        try:
            path = generate_weekly_report(db_path, reports_dir)
            if path:
                generated.append(path)
        except Exception as e:
            import sys
            print(f"[AutoReport] Weekly generation failed: {e}", file=sys.stderr)

    monthly_due = (
        force
        or (
            should_generate_monthly(now)
            and not os.path.exists(
                monthly_report_path(reports_dir, now.year, now.month)
            )
        )
    )
    if monthly_due:
        try:
            path = generate_monthly_report(db_path, reports_dir)
            if path:
                generated.append(path)
        except Exception as e:
            import sys
            print(f"[AutoReport] Monthly generation failed: {e}", file=sys.stderr)

    return generated
