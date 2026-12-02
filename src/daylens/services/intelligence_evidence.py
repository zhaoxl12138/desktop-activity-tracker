"""Durable, privacy-safe evidence used by AI title classification."""

from __future__ import annotations

from functools import wraps
from datetime import datetime
from pathlib import Path

from .classification_decisions import decision_command
from .classification_patterns import (
    delete_pattern, load_patterns, match_pattern, redact_title, save_pattern,
    save_patterns, set_pattern_enabled, update_pattern_category,
)
from .classification_state_service import read_state, state_transaction, write_state


def _queue_operation(function):
    @wraps(function)
    def wrapped(self, *args, **kwargs):
        with state_transaction(self.path.parent):
            self._items = self._load()
            if function.__name__ == 'resolve':
                return decision_command(lambda directory: function(self,*args,**kwargs))(self.path.parent)
            return function(self, *args, **kwargs)
    return wrapped


class ReviewQueue:
    """Bounded local queue of uncertain AI classifications."""

    def __init__(self, directory, *, limit: int = 100):
        self.path = Path(directory) / "classification_reviews.json"
        self.limit = max(1, int(limit))
        self._items = self._load()

    def _load(self) -> dict[str, dict]:
        try:
            data = read_state(self.path.parent, self.path.name, {})
            self._resolved = dict(data.get('resolved', {})) if isinstance(data, dict) else {}
            rows = data.get("items") if isinstance(data, dict) else None
            if not isinstance(rows, list):
                return {}
            return {row["id"]: row for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str)}
        except (OSError, ValueError, TypeError):
            self._resolved = {}
            return {}

    def _save(self) -> None:
        resolved = dict(sorted(self._resolved.items(), key=lambda item:str(item[1]))[-1000:])
        write_state(self.path.parent, self.path.name, {"version": 1, "items": self.items(), 'resolved':resolved})

    def items(self) -> list[dict]:
        return sorted(self._items.values(), key=lambda row: str(row.get("last_seen", "")), reverse=True)

    @_queue_operation
    def upsert(self, context: dict) -> None:
        identity = str(context.get("id") or "")
        if not identity or identity in self._resolved:
            return
        now = datetime.now().isoformat(timespec="microseconds")
        old = self._items.get(identity, {})
        self._items[identity] = {
            "id": identity,
            "manual_id": str(context.get('manual_id') or old.get('manual_id') or '')[:24],
            "app": str(context.get("app") or "")[:80],
            "title": redact_title(context.get("title") or ""),
            "suggested_category": str(context.get("category") or ""),
            "certainty": str(context.get("certainty") or ""),
            "reason": str(context.get("reason") or "")[:80],
            "evidence": list(context.get("evidence") or [])[:8],
            "occurrences": int(old.get("occurrences") or 0) + 1,
            "active_seconds": int(old.get("active_seconds") or 0) + max(0, int(context.get("active_seconds") or 0)),
            "first_seen": old.get("first_seen") or now,
            "last_seen": now,
        }
        ordered = self.items()[:self.limit]
        self._items = {row["id"]: row for row in ordered}
        self._save()

    @_queue_operation
    def ignore(self, identity: str) -> bool:
        removed = self._items.pop(str(identity), None) is not None
        self._resolved[str(identity)] = datetime.now().isoformat(timespec='microseconds')
        if removed:
            self._save()
        return removed

    @_queue_operation
    def resolve(self, identity: str, category: str, *, scope='similar', categories=None) -> dict:
        row = self._items.get(str(identity))
        if row is None:
            raise KeyError(identity)
        from .intelligence_state import save_override, load_overrides, title_context, DEFAULT_SETTINGS
        # Confirmation always saves an exact decision. Similarity is optional.
        save_override(self.path.parent, row['app'], row['title'], category, scope=scope, categories=categories)
        if row.get('manual_id'):
            overrides = load_overrides(self.path.parent)
            context = title_context(row['app'], row['title'], dict(DEFAULT_SETTINGS), 'manual-v1')
            decision = dict(overrides[context['id']])
            overrides[row['manual_id']] = decision
            # The redacted representation must not become a shared exact key.
            if context['id'] != row['manual_id']:
                overrides.pop(context['id'], None)
            write_state(self.path.parent, 'manual_decisions.json', overrides)
        pattern = next((item for item in load_patterns(self.path.parent)
                        if item.get('app') == row['app'] and item.get('example') == row['title']),
                       {'category': category, 'source': '手动'})
        self.ignore(identity)
        return pattern
