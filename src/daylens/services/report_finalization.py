"""Close calendar reports using persisted evidence and publication state."""

from __future__ import annotations

import hashlib
import json
from datetime import date, timedelta
from pathlib import Path
from tempfile import mkdtemp

from .. import database, exporter
from .intelligence_state import atomic_json
from .report_sections import REPORT_WRITE_LOCK, report_file_identity, summary_section


def _state_path(reports_dir):
    return Path(reports_dir) / "report-finalization.json"


def _load_state(reports_dir):
    try:
        state = json.loads(_state_path(reports_dir).read_text(encoding="utf-8"))
        if state.get("version") == 1 and isinstance(state.get("entries"), dict):
            state["entries"] = {name: entry for name, entry in state["entries"].items()
                                if isinstance(entry, dict)}
            return state
    except (OSError, ValueError, AttributeError):
        pass
    return {"version": 1, "entries": {}}


def report_status_entries(reports_dir):
    return _load_state(reports_dir)["entries"]


def report_digest(path, *, native_only=False):
    try:
        content = Path(path).read_bytes()
    except FileNotFoundError:
        return ""
    if native_only:
        text = content.decode("utf-8-sig")
        section = summary_section(text)
        content = text.replace(section, "", 1).strip().encode("utf-8") if section else text.strip().encode("utf-8")
    return hashlib.sha256(content).hexdigest()


def remember_draft(reports_dir, filename):
    path = Path(filename)
    with REPORT_WRITE_LOCK:
        digest = report_digest(path, native_only=True)
        if digest:
            state = _load_state(reports_dir)
            state["entries"].setdefault(path.name, {})["native"] = digest
            atomic_json(_state_path(reports_dir), state)


def may_refresh_draft(reports_dir, filename):
    current = report_digest(filename, native_only=True)
    return not current or current == _load_state(reports_dir)["entries"].get(Path(filename).name, {}).get("native")


def sync_managed_report(filepath, obsidian_path, reports_dir, *, state=None):
    if not obsidian_path:
        return None
    from .report_archive import obsidian_report_destination

    target = Path(filepath)
    state = _load_state(reports_dir) if state is None else state
    entry = state["entries"].setdefault(target.name, {})
    destination = obsidian_report_destination(target.name, obsidian_path)
    digest = report_digest(target)
    if not digest:
        raise FileNotFoundError(target)
    relative = str(target.resolve().relative_to(Path(reports_dir).resolve()))
    try:
        archived = report_digest(destination)
        if archived != digest:
            entry["pending"] = relative
            atomic_json(_state_path(reports_dir), state)
            previous_destination = entry.get("archive_destination")
            prior = entry.get("archived", "") if previous_destination in (None, str(destination)) else ""
            exporter.sync_to_obsidian(
                target, obsidian_path, strict=True,
                expected_destination=prior if archived else "",
            )
    except OSError as error:
        entry.update(pending=relative, sync_error=str(error))
        atomic_json(_state_path(reports_dir), state)
        raise
    if (entry.get("archived") != digest or "pending" in entry
            or entry.get("archive_destination") != str(destination)):
        entry.pop("pending", None)
        entry.pop("sync_error", None)
        entry["archived"] = digest
        entry["archive_destination"] = str(destination)
        atomic_json(_state_path(reports_dir), state)
    return str(destination)


def approve_report_candidate(original, candidate, reports_dir, obsidian_path, expected_identity):
    """Install an explicitly approved final after preserving the versions it replaces."""
    from .report_archive import obsidian_report_destination

    root = Path(reports_dir).resolve()
    candidate = Path(candidate).resolve(strict=True)
    original = Path(original).resolve()
    kind = candidate.parent.name
    if kind not in {"daily", "weekly", "monthly"} or candidate.parent != root / "finals-to-review" / kind:
        raise ValueError("请选择待确认终稿。")
    if original == candidate:
        original = (Path(exporter.daily_report_path(root / kind, date.fromisoformat(candidate.stem).isoformat()))
                    if kind == "daily" else root / kind / candidate.name)
    if not original.is_relative_to(root / kind) or original.name != candidate.name:
        raise ValueError("终稿和原稿的日期或报告类型不一致。")

    def read_existing(path):
        try:
            return path.read_bytes()
        except FileNotFoundError:
            return None

    with REPORT_WRITE_LOCK:
        if report_file_identity(candidate) != expected_identity:
            raise ValueError("终稿已更新，请刷新并重新核对。")
        state = _load_state(root)
        entry = state["entries"].setdefault(candidate.name, {})
        if entry.get("review") is False and original.is_file():
            raise ValueError("这份终稿已确认，请刷新报表列表。")

        approved = candidate.read_bytes()
        if report_file_identity(candidate) != expected_identity:
            raise ValueError("终稿已更新，请刷新并重新核对。")
        previous = read_existing(original)
        destination = obsidian_report_destination(candidate.name, obsidian_path) if obsidian_path else None
        archived = read_existing(destination) if destination is not None else None
        history = None
        if previous is not None or archived is not None:
            history_dir = root / "review-history"
            history_dir.mkdir(exist_ok=True)
            history = Path(mkdtemp(prefix=f"{candidate.stem}-", dir=history_dir))
            if previous is not None:
                (history / "original.md").write_bytes(previous)
            if archived is not None:
                (history / "obsidian-original.md").write_bytes(archived)
        if read_existing(original) != previous:
            raise OSError("原稿已更新，请刷新并重新核对。")

        exporter._replace_report_text(str(original), approved)
        try:
            entry.update(review=False, native=report_digest(original, native_only=True))
            if destination is not None:
                entry["pending"] = str(original.relative_to(root))
                entry.pop("sync_error", None)
                entry["archive_destination"] = str(destination)
                entry["archived"] = hashlib.sha256(archived).hexdigest() if archived is not None else ""
            atomic_json(_state_path(root), state)
        except Exception:
            if previous is None:
                original.unlink(missing_ok=True)
            else:
                exporter._replace_report_text(str(original), previous)
            raise

    result = {"path": str(original), "history": str(history) if history else "", "synced_path": None}
    if obsidian_path:
        try:
            result["synced_path"] = sync_managed_report(original, obsidian_path, root)
        except OSError as error:
            result["sync_error"] = str(error)
    return result


def _month_end(day):
    return (day.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def _periods(recorded, today, since):
    first_day = since - timedelta(days=1)
    first_week_end = since - timedelta(days=since.weekday() + 1)
    first_month_end = since.replace(day=1) - timedelta(days=1)
    selected = set()
    for day in recorded:
        if first_day <= day < today:
            selected.add(("daily", day, day))
        week_end = day + timedelta(days=6 - day.weekday())
        if first_week_end <= week_end < today:
            selected.add(("weekly", week_end - timedelta(days=6), week_end))
        month_end = _month_end(day)
        if first_month_end <= month_end < today:
            selected.add(("monthly", day.replace(day=1), month_end))
    return sorted(selected, key=lambda item: (item[2], item[0]))


def close_recorded_periods(db_path, reports_dir, obsidian_path, *, today=None):
    from .reports_service import list_recorded_dates, monthly_report_path, weekly_report_path

    today = today or date.today()
    generated, failures = [], []
    state = _load_state(reports_dir)
    try:
        since = date.fromisoformat(state["since"])
    except (KeyError, ValueError, TypeError):
        since = today
        state["since"] = today.isoformat()
    base = Path(reports_dir)
    attempted = set()
    recorded = set()
    for day in list_recorded_dates(db_path):
        try:
            recorded.add(date.fromisoformat(day))
        except ValueError:
            continue
    for kind, first, last in _periods(recorded, today, since):
        year, week, _ = first.isocalendar()
        if kind == "daily":
            canonical = Path(exporter.daily_report_path(base / "daily", first.isoformat()))
        elif kind == "weekly":
            canonical = Path(weekly_report_path(reports_dir, year, week))
        else:
            canonical = Path(monthly_report_path(reports_dir, first.year, first.month))
        try:
            revision = database.query_completed_history_revision(db_path, first.isoformat(), last.isoformat())
            if revision is None:
                continue
            revision = list(revision)
            with REPORT_WRITE_LOCK:
                entry = state["entries"].setdefault(canonical.name, {})
                current = report_digest(canonical, native_only=True)
                review = bool(current and current != entry.get("native"))
                target = base / "finals-to-review" / kind / canonical.name if review else canonical
                if entry.get("revision") != revision or entry.get("review") != review or not target.is_file():
                    days = [(first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1)]
                    previous = report_digest(canonical)
                    exporter._export_v2(db_path, kind, days, target, preserve_from=canonical)
                    entry.update(revision=revision, review=review)
                    if not review:
                        entry.setdefault("archived", previous)
                        entry["native"] = report_digest(target, native_only=True)
                    atomic_json(_state_path(reports_dir), state)
                    generated.append(str(target))
            if obsidian_path and not review:
                attempted.add(target.name)
                sync_managed_report(target, obsidian_path, reports_dir, state=state)
        except Exception as error:
            failures.append({"path": str(canonical), "error": str(error)})
    if obsidian_path:
        for name, entry in tuple(state["entries"].items()):
            pending = entry.get("pending")
            if not pending or name in attempted or entry.get("review"):
                continue
            target = (base / pending).resolve()
            if target.name != name or not target.is_relative_to(base.resolve()):
                continue
            try:
                sync_managed_report(target, obsidian_path, reports_dir, state=state)
            except Exception as error:
                failures.append({"path": str(target), "error": str(error)})
    if not _state_path(reports_dir).exists():
        atomic_json(_state_path(reports_dir), state)
    return {"generated_paths": generated, "sync_failures": failures}
