"""Mirror and read daily iPhone Screen Time Markdown exports."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
import logging
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile


_APP_LINE = re.compile(r"(.+?)\s*[(（]([^()（）]+)[)）]")
_DURATION = re.compile(
    r"\s*(?:([0-9]+)\s*(?:小时|小時)\s*)?"
    r"(?:([0-9]+)\s*(?:分钟|分鐘)\s*)?(?:([0-9]+)\s*秒\s*)?"
)
_PHONE_FOLDER = "手机屏幕使用时间"
_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class PhoneUsage:
    apps: list[tuple[str, int]]
    received_days: int
    snapshot_days: int
    unreadable_days: int
    complete_days: int = 0
    unconfirmed_days: int = 0


@dataclass(frozen=True)
class PhoneArchiveSync:
    copied: int
    ready: bool
    received_at: datetime | None
    copied_at: datetime | None
    detail: str


def find_phone_archive(obsidian_path: str) -> Path | None:
    if not obsidian_path:
        return None
    output = Path(obsidian_path).expanduser()
    for folder in (output, *output.parents):
        if folder.name == "桌面活动日报":
            return folder.with_name(_PHONE_FOLDER)
        if (folder / ".obsidian").is_dir():
            return folder / "时间追踪" / _PHONE_FOLDER
    return None


def _parse_day(content: str) -> tuple[datetime, dict[str, tuple[str, int]]]:
    header, section, body = content.replace("\r\n", "\n").partition("\n## App 使用时长\n")
    if not section:
        raise ValueError("Missing App usage section")
    received_at = next(
        (line.removeprefix("received_at: ") for line in header.splitlines()
         if line.startswith("received_at: ")), ""
    )
    timestamp = datetime.fromisoformat(received_at)
    apps = {}
    for line in body.splitlines():
        entry = _APP_LINE.fullmatch(line.strip())
        duration = _DURATION.fullmatch(entry[2]) if entry else None
        if not duration or not any(duration.groups()):
            continue
        name = entry[1].strip()
        key = name.casefold()
        hours, minutes, seconds = (int(part or 0) for part in duration.groups())
        total = hours * 3600 + minutes * 60 + seconds
        if name and (key not in apps or total > apps[key][1]):
            apps[key] = (name, total)
    if not apps:
        raise ValueError("No readable App usage")
    return timestamp, apps


def _coverage(content: str, received_at: datetime, day: date) -> str:
    header = content.partition("## App 使用时长")[0]
    for line in header.splitlines():
        if line in {"coverage: full_day", "coverage: snapshot"}:
            return line.split(": ", 1)[1]
    return "snapshot" if received_at.date() == day else "unconfirmed"


def _capture_time(content: str, received: datetime) -> datetime:
    header = content.partition("## App 使用时长")[0]
    for line in header.splitlines():
        if line.startswith("captured_at: "):
            try:
                return datetime.fromisoformat(line[len("captured_at: "):].replace("Z", "+00:00"))
            except ValueError:
                pass
            break
    return received


def _snapshot_priority(content: str, received: datetime, day: date) -> tuple:
    return _coverage(content, received, day) == "full_day", _capture_time(content, received).astimezone()


def _archive_path(archive: Path, day: date) -> Path:
    return archive / f"{day:%Y}" / f"{day:%Y-%m}" / f"{day.isoformat()}.md"


def _dated_archive_files(archive: Path, through: date):
    for path in archive.glob("????/????-??/????-??-??.md"):
        try:
            day = date.fromisoformat(path.stem)
        except ValueError:
            continue
        if day <= through and path == _archive_path(archive, day):
            yield day, path


def available_phone_days(archive: Path, through: date) -> list[date]:
    days = []
    for day, path in _dated_archive_files(archive, through):
        try:
            _parse_day(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        days.append(day)
    return sorted(days, reverse=True)


class PhoneDateIndex:
    """Keep validity results by file identity, refreshed from a background job."""

    def __init__(self):
        self._entries = {}

    def refresh(self, archive: Path, today: date) -> list[date]:
        entries = {}
        for day, path in _dated_archive_files(archive, today):
            try:
                identity = _file_signature(path)
                previous = self._entries.get(path)
                if previous is not None and previous[0] == identity:
                    valid = previous[1]
                else:
                    try:
                        _parse_day(path.read_text(encoding="utf-8-sig"))
                        valid = True
                    except ValueError:
                        valid = False
                entries[path] = (identity, valid, day)
            except OSError:
                continue
        self._entries = entries
        return sorted((day for _, valid, day in entries.values() if valid), reverse=True)


def _file_signature(path: Path):
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


class PhoneArchiveMirror:
    """Verify changed files on recurring jobs and reread history once per day."""

    def __init__(self) -> None:
        self._verified = {}
        self._last_full_check = None

    def sync(self, source: Path | None, archive: Path, today: date, *, force: bool = False) -> PhoneArchiveSync:
        if force or self._last_full_check != today:
            self._verified.clear()
        result = sync_phone_archive_status(source, archive, today, unchanged=self._verified)
        if source is not None and source.is_dir():
            self._last_full_check = today
        return result


def sync_phone_archive(source: Path, archive: Path, through: date, *, unchanged=None) -> int:
    """Copy new and updated exports without removing existing local dates."""
    copied = 0
    verified = {}
    for day, path in _dated_archive_files(source, through):
        destination = _archive_path(archive, day)
        try:
            key = (path, destination)
            source_signature = target_signature = None
            if unchanged is not None:
                source_signature = _file_signature(path)
                try:
                    target_signature = _file_signature(destination)
                except FileNotFoundError:
                    pass
                if target_signature is not None and unchanged.get(key) == (source_signature, target_signature):
                    verified[key] = (source_signature, target_signature)
                    continue
            incoming = path.read_bytes()
            try:
                existing = destination.read_bytes()
            except FileNotFoundError:
                existing = b""
            if incoming == existing:
                if target_signature is not None:
                    verified[key] = (source_signature, target_signature)
                continue
            incoming_text = incoming.decode("utf-8-sig")
            received_at, _ = _parse_day(incoming_text)
            if existing:
                try:
                    local_text = existing.decode("utf-8-sig")
                    local_at, _ = _parse_day(local_text)
                except ValueError:
                    pass
                else:
                    if _snapshot_priority(local_text, local_at, day) > _snapshot_priority(incoming_text, received_at, day):
                        if target_signature is not None:
                            verified[key] = (source_signature, target_signature)
                        continue

            destination.parent.mkdir(parents=True, exist_ok=True)
            temporary = NamedTemporaryFile(dir=destination.parent, suffix=".tmp", delete=False)
            temp_path = Path(temporary.name)
            try:
                with temporary:
                    temporary.write(incoming)
                    temporary.flush()
                    os.fsync(temporary.fileno())
                temp_path.replace(destination)
                copied += 1
            finally:
                temp_path.unlink(missing_ok=True)
            if unchanged is not None:
                verified[key] = (source_signature, _file_signature(destination))
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            _LOG.warning("Could not copy the phone export for %s", day, exc_info=True)
            continue
    if unchanged is not None:
        unchanged.clear()
        unchanged.update(verified)
    return copied


def sync_phone_archive_status(source: Path | None, archive: Path, today: date, *, unchanged=None) -> PhoneArchiveSync:
    if source is None or not source.is_dir():
        return PhoneArchiveSync(0, False, None, None, "Daylog 归档暂不可用")
    count = sync_phone_archive(source, archive, today, unchanged=unchanged)
    yesterday = today - timedelta(days=1)
    received_at = None
    try:
        source_text = _archive_path(source, yesterday).read_text(encoding="utf-8-sig")
        received_at, _ = _parse_day(source_text)
    except FileNotFoundError:
        return PhoneArchiveSync(count, False, None, None, "等待昨天的手机数据")
    except (OSError, ValueError):
        return PhoneArchiveSync(count, False, None, None, "昨天的手机数据无法读取")
    try:
        destination = _archive_path(archive, yesterday)
        local_text = destination.read_text(encoding="utf-8-sig")
        local_at, _ = _parse_day(local_text)
        if local_text == source_text or _snapshot_priority(local_text, local_at, yesterday) > _snapshot_priority(source_text, received_at, yesterday):
            copied_at = datetime.fromtimestamp(destination.stat().st_mtime)
            return PhoneArchiveSync(count, True, received_at, copied_at, "昨天的数据已复制")
    except (OSError, ValueError):
        pass
    return PhoneArchiveSync(count, False, received_at, None, "昨天的数据尚未复制，将重试")


def load_phone_usage(archive: Path, start: date, end: date, *, complete_only: bool = False) -> PhoneUsage:
    totals = {}
    received = snapshots = unreadable = complete = unconfirmed = 0
    for delta in range((end - start).days + 1):
        day = start + timedelta(days=delta)
        path = _archive_path(archive, day)
        try:
            content = path.read_text(encoding="utf-8-sig")
            timestamp, apps = _parse_day(content)
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            unreadable += 1
            continue
        received += 1
        coverage = _coverage(content, timestamp, day)
        snapshots += coverage == "snapshot"
        complete += coverage == "full_day"
        unconfirmed += coverage == "unconfirmed"
        if complete_only and coverage != "full_day":
            continue
        for key, (name, seconds) in apps.items():
            label, total = totals.get(key, (name, 0))
            totals[key] = (label, total + seconds)
    ranked = sorted(totals.values(), key=lambda app: (-app[1], app[0].casefold()))
    return PhoneUsage(ranked, received, snapshots, unreadable, complete, unconfirmed)
