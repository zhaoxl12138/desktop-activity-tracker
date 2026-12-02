"""Calendar routing and Windows publication coordination for vault copies."""
import calendar
import hashlib
import os
import re
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path


def daily_report_path(output_dir: str, date_str: str) -> str:
    """Nested path: reports/daily/YYYY/YYYY-MM/YYYY-MM-DD.md"""
    year = date_str[:4]
    month = date_str[:7]
    return os.path.join(output_dir, year, month, f"{date_str}.md")



def week_dates(year, week_number):
    """Return list of 7 date strings (Mon-Sun) for an ISO week number."""
    jan4 = date(year, 1, 4)
    monday = jan4 - timedelta(days=jan4.isoweekday() - 1) + timedelta(weeks=week_number - 1)
    return [(monday + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7)]



def month_dates(year, month):
    """Return list of date strings for all days in a month."""
    days_in_month = calendar.monthrange(year, month)[1]
    first = date(year, month, 1)
    return [(first + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days_in_month)]



def weekly_report_path(reports_dir: str, year: int = None, week_number: int = None) -> str:
    """Return the file path for the weekly report (current or specified period)."""
    if year is None or week_number is None:
        today = date.today()
        year, week_number, _ = today.isocalendar()
    dates = week_dates(year, week_number)
    return os.path.join(reports_dir, "weekly", f"{dates[0]}_{dates[-1]}_weekly.md")



def monthly_report_path(reports_dir: str, year: int = None, month: int = None) -> str:
    """Return the file path for the monthly report (current or specified period)."""
    if year is None or month is None:
        today = date.today()
        year = today.year
        month = today.month
    return os.path.join(reports_dir, "monthly", f"{year}-{month:02d}_monthly.md")



def report_calendar_date(filename: str) -> date | None:
    name = Path(filename).name
    try:
        weekly = re.fullmatch(r'(\d{4}-\d{2}-\d{2})_(\d{4}-\d{2}-\d{2})_weekly\.md', name)
        if weekly:
            start, end = (date.fromisoformat(value) for value in weekly.groups())
            return end if 0 <= (end-start).days <= 6 else None
        monthly = re.fullmatch(r'(\d{4})-(\d{2})_monthly\.md', name)
        if monthly:
            return date(int(monthly[1]), int(monthly[2]), 1)
        daily = re.fullmatch(r'(\d{4}-\d{2}-\d{2})\.(?:md|csv)', name)
        return date.fromisoformat(daily[1]) if daily else None
    except ValueError:
        return None


def obsidian_report_destination(filename: str, configured_path: str) -> Path:
    root = Path(configured_path)
    day = report_calendar_date(filename)
    if day is None:
        return root / Path(filename).name
    if re.fullmatch(r'\d{4}', root.name):
        root = root.parent
    elif re.fullmatch(r'\d{4}-\d{2}', root.name) and root.parent.name == root.name[:4]:
        root = root.parent.parent
    return root / f'{day.year:04d}' / day.strftime('%Y-%m') / Path(filename).name


@contextmanager
def report_path_lock(destination: Path, timeout_message: str):
    """Serialize one report resource across Windows processes."""
    if os.name != 'nt':
        yield
        return
    import win32event

    canonical = os.path.normcase(str(destination.resolve()))
    key = hashlib.sha256(canonical.encode('utf-8')).hexdigest()
    mutex = win32event.CreateMutex(None, False, 'Global\\DayLens_ObsidianSync_' + key)
    try:
        acquired = win32event.WaitForSingleObject(mutex, 5_000)
        if acquired not in (win32event.WAIT_OBJECT_0, win32event.WAIT_ABANDONED):
            raise TimeoutError(timeout_message)
        try:
            yield
        finally:
            win32event.ReleaseMutex(mutex)
    finally:
        mutex.Close()


def obsidian_publication_lock(destination: Path):
    return report_path_lock(destination, 'Obsidian 正在同步此报告，请稍后重试')
