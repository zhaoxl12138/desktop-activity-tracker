"""Shared goal evidence for report generation, finalization, and freshness."""

from datetime import date
import hashlib
import json
import re

from ..app_paths import AppPaths
from .daily_goal_service import GoalStore, _read as read_goal_state

_REPORT_METADATA = re.compile(r"^<!-- daylens-report:(.*?) -->$", re.MULTILINE)
_MAX_STATE_BYTES = 8 * 1024 * 1024


def _fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=True, sort_keys=True).encode()).hexdigest()


def goal_plan_fingerprint(state, dates):
    return _fingerprint({day: state["days"].get(day, []) for day in dates})


def goal_assignment_fingerprint(assignments):
    return _fingerprint(assignments)


def _read_committed(store, read, default):
    def signature():
        try:
            info = store.path.stat()
        except FileNotFoundError:
            return None
        if info.st_size > _MAX_STATE_BYTES:
            raise ValueError("目标状态文件过大")
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns

    before = signature()
    if store.pending.exists():
        raise RuntimeError("目标状态正在更新")
    state = read(store.path) or default
    if store.pending.exists() or signature() != before:
        raise RuntimeError("目标状态正在更新")
    return state


def load_report_goal_inputs(db_path, dates, *, read_only=False):
    directory = AppPaths.from_database(db_path).intelligence_dir
    goals = GoalStore(directory)
    state = (
        _read_committed(goals, read_goal_state, {"revision": 0, "days": {}})
        if read_only else goals.load()
    )
    targets = {
        goal["target_id"] for day in dates for goal in state["days"].get(day, [])
        if goal.get("target_kind") == "task"
    }
    if not targets:
        return state, {}, False

    from .task_decision_service import TaskDecisionStore, _read as read_task_state

    tasks = TaskDecisionStore(directory)
    decisions = (
        _read_committed(tasks, read_task_state, {"assignments": {}})
        if read_only else tasks.load()
    )
    relevant = {identity: task for identity, task in decisions["assignments"].items() if task in targets}
    return state, relevant, True


def report_goal_revision(db_path, dates):
    try:
        state, assignments, _ = load_report_goal_inputs(db_path, dates)
        return [goal_plan_fingerprint(state, dates), goal_assignment_fingerprint(assignments)]
    except (OSError, RuntimeError, ValueError, KeyError):
        return ["unavailable"]


def native_goal_freshness(db_path, content):
    match = _REPORT_METADATA.search(content.replace("\r\n", "\n"))
    if not match:
        return "none", ""
    try:
        identity = json.loads(match[1])
        days = identity["goal_dates"]
        if (
            not isinstance(days, list) or len(days) > 31
            or any(date.fromisoformat(day).isoformat() != day for day in days)
            or not identity.get("goal_fingerprint")
        ):
            raise ValueError("报告缺少目标证据")
        state, assignments, has_tasks = load_report_goal_inputs(db_path, days, read_only=True)
        saved_assignment = identity.get("goal_assignment_fingerprint")
        if (
            goal_plan_fingerprint(state, days) != identity["goal_fingerprint"]
            or saved_assignment and goal_assignment_fingerprint(assignments) != saved_assignment
        ):
            return "stale", "目标依据已变化，请更新原生报告"
        if has_tasks and not saved_assignment:
            return "unverifiable", "旧报告未记录任务归属依据，请更新原生报告"
        return "current", "原生目标依据一致"
    except RuntimeError:
        return "unverifiable", "原生目标状态暂无法验证"
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return "unverifiable", "原生目标依据无法验证"
