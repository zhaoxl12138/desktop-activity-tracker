"""Preserve the AI appendix across all native Markdown export paths."""

import threading
import re
import hashlib
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from .classification_state_service import atomic_json
from .report_archive import report_path_lock


REPORT_WRITE_LOCK = threading.RLock()
START = '<!-- daylens-ai-summary:start -->'
END = '<!-- daylens-ai-summary:end -->'
_REPORT_KINDS = {"daily", "weekly", "monthly"}


def is_report_candidate(path):
    path = Path(path)
    return any(
        candidate.parent.name in _REPORT_KINDS and candidate.parent.parent.name == "finals-to-review"
        for candidate in (path, path.resolve())
    )


def report_file_identity(path, info=None):
    path = Path(path)
    info = path.stat() if info is None else info
    return (str(path), info.st_mtime_ns, info.st_size, info.st_dev, info.st_ino)


def summary_section(text):
    start = text.find(START)
    end = text.find(END, start)
    if start >= 0 and end >= start:
        return text[start:end + len(END)]
    return ''


def preserve_summary(path, content):
    path = Path(path)
    if path.suffix.lower() != '.md' or START in content or not path.exists():
        return content
    # Preserve original CRLF/LF bytes inside the AI appendix.
    with path.open(encoding='utf-8', newline='') as handle:
        section = summary_section(handle.read())
    return content.rstrip() + '\n\n' + section + '\n' if section else content


def replace_report_text(filepath: str, content: str | bytes) -> None:
    """Write a report through a same-directory temp file and atomic replace."""
    destination = Path(filepath).absolute()
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(
        prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content.encode("utf-8") if isinstance(content, str) else content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, destination)
    finally:
        Path(temp_path).unlink(missing_ok=True)


def atomic_write_report_text(filepath: str, content: str) -> None:
    if str(filepath).lower().endswith('.md'):
        from ..time_model import TIME_DEFINITION
        if TIME_DEFINITION not in content:
            content += '\n\n> 时间定义：' + TIME_DEFINITION + '\n'
    with REPORT_WRITE_LOCK:
        replace_report_text(filepath, preserve_summary(filepath, content))


def attach_summary(path, text, evidence=None):
    path = Path(path)
    with REPORT_WRITE_LOCK:
        original = path.read_text(encoding='utf-8') if path.exists() else ''
        if summary_section(original):
            return
        # Model content remains literal text, including possible HTML/links.
        fence = '`' * max(3, max((len(x) for x in re.findall(r'`+', text)), default=0) + 1)
        safe_text = text.replace(START, '').replace(END, '')
        body = f'## 智能汇总\n\n{fence}text\n{safe_text}\n{fence}\n'
        metadata = ''
        if evidence and evidence.get('evidence_fingerprint'):
            from .report_evidence_service import report_dates
            kind, period = evidence['kind'], evidence['period']
            if kind == 'weekly':
                year, week = period.split('-W')
                day = date.fromisocalendar(int(year), int(week), 7)
            elif kind == 'monthly':
                import calendar
                year, month = map(int, period.split('-'))
                day = date(year, month, calendar.monthrange(year, month)[1])
            else:
                day = date.fromisoformat(period)
            identity = {'kind':kind, 'dates':report_dates(kind,day),
                        'fingerprint':evidence['evidence_fingerprint'],
                        'body_hash':hashlib.sha256(body.encode()).hexdigest(),
                        'dependencies':evidence.get('source_reviews',[]),
                        'facts_version':evidence.get('facts_version'),
                        'facts_hash':hashlib.sha256(json.dumps(evidence['facts'],ensure_ascii=False,sort_keys=True).encode()).hexdigest() if 'facts' in evidence else None,
                        'privacy_revision':evidence.get('privacy_revision'),
                        'prompt_hash':evidence.get('prompt_hash')}
            encoded = json.dumps(identity,ensure_ascii=True,separators=(',',':'))
            encoded = encoded.replace('<','\\u003c').replace('>','\\u003e')
            metadata = '<!-- daylens-ai-evidence:'+encoded+' -->\n'
        appendix = f'{START}\n{metadata}{body}{END}'
        atomic_write_report_text(str(path), original.rstrip() + '\n\n' + appendix + '\n')


def _state_path(reports_dir):
    return Path(reports_dir) / "report-finalization.json"


@contextmanager
def report_state_lock(reports_dir):
    with report_path_lock(_state_path(reports_dir), "报告状态正在更新，请稍后重试"), REPORT_WRITE_LOCK:
        yield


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
        text = content.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
        section = summary_section(text)
        content = text.replace(section, "", 1).strip().encode("utf-8") if section else text.strip().encode("utf-8")
    return hashlib.sha256(content).hexdigest()


def may_refresh_draft(reports_dir, filename):
    current = report_digest(filename, native_only=True)
    return not current or current == _load_state(reports_dir)["entries"].get(Path(filename).name, {}).get("native")


def publish_generated_report(reports_dir, kind, canonical, write_report):
    """Route a new draft to the existing approval flow when native edits exist."""
    canonical = Path(canonical)
    with report_state_lock(reports_dir):
        state = _load_state(reports_dir)
        entry = state["entries"].setdefault(canonical.name, {})
        current = report_digest(canonical, native_only=True)
        review = bool(current and current != entry.get("native"))
        target = (Path(reports_dir) / "finals-to-review" / kind / canonical.name
                  if review else canonical)
        write_report(target, current if not review else None)
        entry["review"] = review
        if not review:
            entry["native"] = report_digest(target, native_only=True)
        atomic_json(_state_path(reports_dir), state)
        return str(target)
