"""Title redaction, exact decision reads and local similarity patterns."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime

from .classification_state_service import read_state, state_operation, write_state
from .intelligence_client import LEGAL_CATEGORIES


_BROWSER_SUFFIX = re.compile(
    r'\s*[-—|]\s*(?:Google Chrome|Microsoft Edge|Mozilla Firefox|'
    r'360(?:安全|极速)?浏览器\w*|Chrome|Edge)\s*$', re.I,
)


def redact_title(title: str) -> str:
    value = str(title or '').strip()
    value = re.sub(r'https?://\S+|www\.\S+', '[网址]', value, flags=re.I)
    value = re.sub(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', '[邮箱]', value)
    value = re.sub(r'(?<!\d)\d{7,}(?!\d)', '[号码]', value)
    value = re.sub(r'(?:[A-Za-z]:[\\/]|\\\\)[^\r\n]*', '[路径]', value)
    value = re.sub(r'(?i)\b(?:sk-|Bearer\s+)[A-Za-z0-9_-]+', '[密钥]', value)
    return _BROWSER_SUFFIX.sub('', re.sub(r'\s+', ' ', value).strip())[:180]


def _valid_custom(value):
    from ..category_registry import TIMING_POLICIES
    return value.get('custom_category') is True and value.get('timing_policy_id') in TIMING_POLICIES


def load_overrides(directory):
    try:
        data = read_state(directory, 'manual_decisions.json', {})
        if not isinstance(data, dict):
            return {}
        return {key: value for key, value in data.items()
                if isinstance(value, dict) and isinstance(value.get('category'), str)
                and (value['category'] in LEGAL_CATEGORIES or _valid_custom(value))}
    except (OSError, ValueError, TypeError):
        return {}


def _pattern_tokens(title: str) -> frozenset[str]:
    value = redact_title(title).casefold()
    value = re.sub(r"\b20\d{2}[-/.年]\d{1,2}(?:[-/.月]\d{1,2}日?)?\b", " ", value)
    value = re.sub(r"\b\d{1,2}:\d{2}(?::\d{2})?\b", " ", value)
    value = re.sub(r"\d+", " ", value)
    segments = re.findall(r"[a-z][a-z0-9_+-]{2,}|[\u3400-\u9fff]{2,}", value)
    tokens: set[str] = set()
    for segment in segments:
        if segment in {'网址', '邮箱', '号码', '路径', '密钥'}:
            continue
        if re.fullmatch(r"[\u3400-\u9fff]+", segment):
            if len(segment) <= 3:
                tokens.add(segment)
            else:
                tokens.update(segment[index:index + 3] for index in range(len(segment) - 2))
        else:
            tokens.add(segment)
    return frozenset(tokens)


def _pattern_id(process: str, tokens: frozenset[str]) -> str:
    raw = f"{str(process).strip().casefold()}|{'|'.join(sorted(tokens))}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def load_patterns(directory) -> list[dict]:
    try:
        data = read_state(directory, 'title_patterns.json', {})
        rows = data.get("patterns") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            return []
        return [row for row in rows if isinstance(row, dict) and
                (row.get("category") in LEGAL_CATEGORIES or _valid_custom(row))]
    except (OSError, ValueError, TypeError):
        return []


def save_patterns(directory, patterns: list[dict]) -> None:
    write_state(directory, 'title_patterns.json', {"version": 1, "patterns": patterns})


@state_operation
def save_pattern(directory, process, title, category, *, categories=None) -> dict:
    from ..category_registry import category_definition
    definition = category_definition(category, categories)
    if definition is None or not definition.manual_allowed or category in {"browser_general", "other"}:
        raise ValueError("不支持的分类")
    app = str(process or "").strip().casefold()
    example = redact_title(title)
    tokens = _pattern_tokens(example)
    if not app or len(tokens) < 2:
        raise ValueError("标题信息不足，无法形成相似模式")
    now = datetime.now().isoformat(timespec="seconds")
    identity = _pattern_id(app, tokens)
    patterns = load_patterns(directory)
    row = {
        "id": identity,
        "app": app[:80],
        "category": category,
        "example": example,
        "tokens": sorted(tokens),
        "enabled": True,
        "created_at": now,
        "last_used_at": now,
        "hit_count": 0,
    }
    if category not in LEGAL_CATEGORIES:
        row.update(custom_category=True, timing_policy_id=definition.timing_policy)
    patterns = [item for item in patterns if item.get("id") != identity]
    patterns.append(row)
    save_patterns(directory, patterns[-100:])
    return row


@state_operation
def set_pattern_enabled(directory, pattern_id: str, enabled: bool, *, include_exact=True) -> bool:
    patterns = load_patterns(directory)
    changed = False
    for row in patterns:
        if row.get("id") == pattern_id:
            row["enabled"] = bool(enabled)
            changed = True
    if changed:
        save_patterns(directory, patterns)
        if include_exact:
            _update_linked_decisions(directory, pattern_id, enabled=bool(enabled))
    return changed


def _update_linked_decisions(directory, pattern_id, **fields):
    overrides = load_overrides(directory)
    changed = False
    for decision in overrides.values():
        if decision.get('pattern_id') == pattern_id:
            decision.update(fields)
            changed = True
    if changed:
        write_state(directory, 'manual_decisions.json', overrides)


@state_operation
def update_pattern_category(directory, pattern_id: str, category: str, *, categories=None) -> bool:
    """Keep pattern identity and matching exact manual decisions consistent."""
    from ..category_registry import category_definition
    definition = category_definition(category,categories)
    if definition is None or not definition.manual_allowed:
        raise ValueError('不支持的分类')
    patterns = load_patterns(directory)
    row = next((item for item in patterns if item.get('id') == pattern_id), None)
    if row is None:
        return False
    if row.get('category') == category:
        return True
    overrides = load_overrides(directory)
    for identity, decision in overrides.items():
        if decision.get('pattern_id') == pattern_id:
            decision['category'] = category
            if category not in LEGAL_CATEGORIES:
                decision.update(custom_category=True, timing_policy_id=definition.timing_policy)
    # Write exact decisions first: these take precedence in the classifier.
    if overrides:
        write_state(directory, 'manual_decisions.json', overrides)
    row['category'] = category
    if category not in LEGAL_CATEGORIES:
        row.update(custom_category=True, timing_policy_id=definition.timing_policy)
    save_patterns(directory, patterns)
    return True


@state_operation
def delete_pattern(directory, pattern_id: str) -> bool:
    patterns = load_patterns(directory)
    kept = [row for row in patterns if row.get("id") != pattern_id]
    if len(kept) == len(patterns):
        return False
    save_patterns(directory, kept)
    _update_linked_decisions(directory, pattern_id, enabled=False)
    return True


def match_pattern(patterns: list[dict], process, title, *, threshold: float = 0.72) -> dict | None:
    app = str(process or "").strip().casefold()
    candidate = _pattern_tokens(title)
    if len(candidate) < 2:
        return None
    best: tuple[float, dict] | None = None
    for row in patterns:
        if not row.get("enabled", True) or row.get("app") != app:
            continue
        stored = frozenset(str(value) for value in row.get("tokens", []) if value)
        overlap = candidate & stored
        if len(overlap) < 2:
            continue
        score = len(overlap) / len(candidate | stored)
        coverage = len(overlap) / min(len(candidate), len(stored))
        strong_shared_phrase = len(overlap) >= 4 and coverage >= 0.55
        if (score >= threshold or strong_shared_phrase) and (best is None or score > best[0]):
            best = (score, row)
    if best is None:
        return None
    score, row = best
    return {
        "status": "applied",
        "source": "人工模式",
        "category": row["category"],
        "suggested_category": row["category"],
        "certainty": "high",
        "reason": "命中用户确认的相似标题模式",
        "evidence": ["manual_pattern"],
        "pattern_id": row["id"],
        "apply": True,
        "similarity": round(score, 3),
    }
