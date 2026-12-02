"""Turn foreground samples into bounded, persistable usage sessions."""

import copy
import ctypes
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .measurement import PlaybackState
from .window_detector import is_shell_desktop_window


# ── Input polling (cursor + keyboard, immune to phantom HID events) ──

class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def _get_cursor_pos():
    pt = _POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return (pt.x, pt.y)


def _get_keyboard_snapshot() -> bytes:
    """Return 256-byte snapshot using GetAsyncKeyState (works from any thread).

    Unlike GetKeyboardState which requires a message pump, GetAsyncKeyState
    reads the physical key state directly.
    - 0x8000: key currently held down
    - 0x0001: key was pressed since last call (catches quick taps between ticks)
    """
    buf = bytearray(256)
    for vk in range(256):
        state = ctypes.windll.user32.GetAsyncKeyState(vk)
        if state & 0x8001:  # currently down OR pressed since last poll
            buf[vk] = 0x80
    return bytes(buf)


# ── Browser title normalization patterns ──

BROWSER_SUFFIXES = [
    " - Google Chrome", " - Microsoft Edge", " — Mozilla Firefox",
    " - Internet Explorer", " - Chromium",
]

_BROWSER_PROCS = {"chrome.exe", "msedge.exe", "msedgewebview2.exe", "iexplore.exe", "firefox.exe", "chromium.exe"}

_NUMERIC_PARENTHESIS = re.compile(r'\(\d+\)')
_DYNAMIC_TITLE_PREFIX = re.compile(r'^[\u2800-\u28ff\u25e0-\u25ff\u2600-\u27bf]+\s+')


def normalize_window_title(process_name, window_title):
    """Strip browser/editor suffixes and remove noise to get a stable session key.

    Returns the normalized title, or empty string if nothing meaningful remains.
    """
    if not window_title:
        return ""

    title = window_title.strip()
    is_browser = (process_name or "").lower() in _BROWSER_PROCS

    title = _DYNAMIC_TITLE_PREFIX.sub('', title).strip()

    # Strip known browser suffixes
    for suffix in BROWSER_SUFFIXES:
        if title.lower().endswith(suffix.lower()):
            title = title[:-len(suffix)].strip()

    # Remove trailing number counts like "Inbox (3)"
    title = _NUMERIC_PARENTHESIS.sub('', title).strip()

    # For titles with separators, extract the meaningful segment:
    # - Browsers: rightmost segment (website name)
    #   "Foo - Gmail - Google Chrome" → "Gmail"
    # - Non-browsers: leftmost segment (file/document name)
    #   "main.py - Visual Studio Code" → "main.py"
    for sep in [" - ", " — ", " | "]:
        if sep in title:
            parts = [p.strip() for p in title.split(sep) if p.strip()]
            if parts:
                title = parts[0] if not is_browser else parts[-1]

    # Clean up any remaining numeric counts
    title = _NUMERIC_PARENTHESIS.sub('', title).strip()

    return title


# ── Transient window title filter ──────────────────────────────────
# Video players briefly expose internal widget class names (e.g.
# "QyWindow.GroupName.QyPlayerApp-Shadow") during buffering, ad
# breaks, or overlay transitions. These are code identifiers, not
# real content titles, and should never trigger a title_change split.
#
# Strategy: detect structural traits of internal window class names
# rather than hardcoding vendor-specific strings. Works across all
# players (iQiyi, Tencent Video, PotPlayer, VLC, etc.).

# Dot-separated CamelCase namespace: "Foo.Bar.Baz-Suffix"
_INTERNAL_CLASS_PATH = re.compile(r'\w+\.\w+(?:\.\w+)*')

# Internal window class name suffixes
_INTERNAL_WND_SUFFIX = re.compile(
    r'(?:Wnd|Dlg|Ctrl|Shadow|Overlay|Popup|Child|Host|Panel'
    r'|Container|Widget|Window|Frame)$'
)


def _is_transient_title(title: str) -> bool:
    """Return True if title is a transient/internal player window title."""
    if not title:
        return True
    # Real content titles always contain natural language
    # (spaces for word separation, or CJK characters).
    has_spaces = ' ' in title
    has_cjk = any('一' <= c <= '鿿' for c in title)
    if has_spaces or has_cjk:
        return False
    # Dot-separated class path → internal Qt/UI framework name
    if _INTERNAL_CLASS_PATH.search(title):
        return True
    # Common internal window class name suffixes
    if _INTERNAL_WND_SUFFIX.search(title):
        return True
    return False


# ── Session data class ──


# ── Activity domains for session grouping ──────────────────────────
# Sessions split only when the user crosses domain boundaries,
# not within the same domain. This keeps work-tool hopping
# (VS Code ↔ Obsidian ↔ Chrome) as one continuous session.

_ACTIVITY_DOMAINS: dict[str, set[str]] = {
    "work_study": {
        "coding", "ai_tools", "reading", "creative", "tools",
        "browser_general", "office",
    },
    "entertainment": {"video", "gaming"},
    "social":       {"social"},
}

from .category_registry import AI_CATEGORY_IDS
_AI_APPLIED_CATEGORIES = AI_CATEGORY_IDS

def _get_domain(category_key: str) -> str:
    if not category_key:
        return "idle"
    if category_key == 'finance':
        return 'finance'
    for domain, keys in _ACTIVITY_DOMAINS.items():
        if category_key in keys:
            return domain
    return "idle" if category_key in {"idle", "other"} else "work_study"


@dataclass
class ActivitySession:
    session_id: str
    start_time: datetime
    end_time: datetime
    date: str
    process_name: str
    exe_path: str
    window_title: str
    normalized_title: str
    category_key: str
    category_name: str
    active_rule: str
    duration_seconds: int = 0
    effective_seconds: int = 0
    idle_seconds: int = 0
    switch_reason: str = ""
    initial_title: str = ""
    _db_row_id: int = field(default=-1, repr=False)
    engaged_seconds: int = 0
    passive_seconds: int = 0
    metric_version: str = "attention-v1"
    classification_version: str = "legacy"


class AttentionRewriteBackpressure(RuntimeError):
    """Raised before sampling when corrected sessions have no durable owner."""


# ── Session tracker state machine ──


class SessionTracker:
    """Manages the current ActivitySession lifecycle.

    The caller (RecordingWorker) is responsible for pause/stop control.
    This class only handles session state transitions and counter ticks.
    """

    def __init__(self, config, classifier,
                 on_session_end=None, on_flush=None,
                 audio_detector=None, monotonic_clock=None,
                 on_session_rewrite=None,
                 on_ai_classification_applied=None, *,
                 account_elapsed_time=False):
        tracker = config.get("tracker", {})
        self.sample_interval = tracker.get("sample_interval_seconds",
            config.get("sample_interval_seconds", 1))
        self.flush_interval = tracker.get("flush_interval_seconds",
            config.get("flush_interval_seconds", 5))
        self.idle_threshold = tracker.get("idle_threshold_seconds",
            config.get("idle_threshold_seconds", 60))
        self.entertainment_idle_threshold = tracker.get(
            "entertainment_idle_threshold_seconds", 300)
        self.min_session = tracker.get("min_session_seconds",
            config.get("min_session_seconds", 1))
        self.cross_group_grace = tracker.get("cross_group_grace_seconds", 30)

        self.classifier = classifier
        self.classification_version = getattr(
            classifier,
            "classification_version",
            "legacy",
        )
        self._on_session_end = on_session_end
        self._on_flush = on_flush
        self._last_submitted_session_id = None
        # Rewrites are idempotent upserts of an already-ended session_id.
        # They intentionally use a distinct callback from lifecycle events.
        self._on_session_rewrite = on_session_rewrite
        self._on_ai_classification_applied = on_ai_classification_applied
        self._delivered_ai_classifications: dict[tuple[str, str, str], None] = {}
        self._audio_detector = audio_detector
        self._monotonic_clock = monotonic_clock or time.monotonic
        self._last_flush_at = self._monotonic_clock()

        self._current: ActivitySession | None = None
        self._pending_switch: dict | None = None  # cross-domain grace period state
        self._tick_count = 0
        self._last_pid = None
        self._last_process_name = ""
        self._last_exe_path = ""

        # Idle detection via cursor position + keyboard state.
        # Phantom HID events reset GetLastInputInfo() but don't move the
        # mouse or press keys, so we track those directly.
        self._persistent_idle: float = 0.0
        self._last_cursor_pos: tuple[int, int] | None = None
        self._last_kb_state: bytes | None = None
        self._activity_from_hook: bool = False  # set by pynput listener
        self._idle_corrected: bool = False  # back-correct threshold window once per idle period
        self._awaiting_activity: bool = False  # don't create new session while idle after auto-close
        self._last_tick_wall_time: datetime | None = None
        self._last_tick_monotonic: float | None = None
        self._account_elapsed_time = account_elapsed_time
        self._uncredited_seconds = 0.0
        self._tick_seconds = self.sample_interval
        self._last_attention_state: str = "idle"
        self._video_silent_idle: float = 0.0
        self._provisional_attention: list[dict] = []
        self._pending_attention_rewrites: dict[str, ActivitySession] = {}
        self._requested_rewrite_capacity = max(
            1,
            int(tracker.get("attention_rewrite_queue_size", 100)),
        )
        self._max_pending_attention_rewrites = (
            self._requested_rewrite_capacity
        )
        self._rewrite_backpressured = False

    # ── Public API ──────────────────────────────────────────────────

    @property
    def current_session(self) -> ActivitySession | None:
        return self._current

    @property
    def recovery_tail(self) -> ActivitySession | None:
        """Preserve unresolved observations that qualify for normal persistence."""
        if self._current is None:
            return None
        session = copy.copy(self._current)
        if self._pending_switch is not None:
            self._credit_pending_to_session(
                session, self._pending_switch, transfer_provisional=False
            )
        if not self._should_persist(session):
            return None
        session.end_time = self._close_observed_interval(session)
        session.switch_reason = session.switch_reason or "shutdown"
        return session

    def pending_rewrite_sessions(self) -> tuple[ActivitySession, ...]:
        """Return detached rewrite copies for persistence or recovery."""
        return tuple(
            copy.deepcopy(session)
            for session in self._pending_attention_rewrites.values()
        )

    @property
    def rewrite_capacity_requested(self) -> int:
        return self._requested_rewrite_capacity

    @property
    def rewrite_capacity_effective(self) -> int:
        return self._max_pending_attention_rewrites

    def set_rewrite_capacity(self, capacity: int) -> None:
        """Apply capacity only after already-reserved rewrite IDs are safe."""
        self._requested_rewrite_capacity = max(1, int(capacity))
        self._refresh_rewrite_capacity()

    def drain_pending_rewrites(self) -> bool:
        """Offer every tracker-owned rewrite to the explicit rewrite callback."""
        return self._retry_attention_rewrites()

    def acknowledge_pending_rewrites(self, session_ids) -> None:
        """Release rewrites only after another owner durably stores them."""
        for session_id in session_ids:
            self._pending_attention_rewrites.pop(str(session_id), None)
        self._refresh_rewrite_capacity()
        if len(self._pending_attention_rewrites) < self._max_pending_attention_rewrites:
            self._rewrite_backpressured = False

    def finish_current(self, reason="manual"):
        """End the current session without starting a replacement session."""
        if not self._retry_attention_rewrites():
            return False
        if self._current is None:
            if reason == "paused":
                self._reset_sample_timing()
            return True
        if self._pending_switch is not None:
            self._credit_pending_to_session(self._current, self._pending_switch)
            self._pending_switch = None
        self._current.end_time = self._close_observed_interval(self._current)
        self._current.switch_reason = reason
        persisted = self._emit_session()
        if persisted:
            self._provisional_attention.clear()
            self._refresh_rewrite_capacity()
            if reason == "paused":
                self._reset_sample_timing()
        return persisted

    def replace_classifier(self, replacement_classifier) -> bool:
        """Atomically replace rules, splitting sessions when their version changes."""
        if not self._retry_attention_rewrites():
            return False
        replacement_version = getattr(
            replacement_classifier,
            "classification_version",
            "legacy",
        )
        if replacement_version == self.classification_version:
            self.classifier = replacement_classifier
            return True

        session = self._current
        if session is not None:
            original_state = (
                session.end_time,
                session.switch_reason,
                session.duration_seconds,
                session.engaged_seconds,
                session.passive_seconds,
                session.effective_seconds,
                session.idle_seconds,
            )
            session.end_time = self._close_observed_interval(session)
            session.switch_reason = "classification_change"
            pending = self._pending_switch
            if pending is not None:
                self._credit_pending_to_session(
                    session,
                    pending,
                    transfer_provisional=False,
                )
            try:
                persisted = self._emit_session()
            except Exception:
                (
                    session.end_time,
                    session.switch_reason,
                    session.duration_seconds,
                    session.engaged_seconds,
                    session.passive_seconds,
                    session.effective_seconds,
                    session.idle_seconds,
                ) = original_state
                raise
            if not persisted:
                (
                    session.end_time,
                    session.switch_reason,
                    session.duration_seconds,
                    session.engaged_seconds,
                    session.passive_seconds,
                    session.effective_seconds,
                    session.idle_seconds,
                ) = original_state
                return False
            if pending is not None:
                self._reassign_provisional_owner(pending, session)
                self._mark_provisional_persisted(session)

        self._pending_switch = None
        self.classifier = replacement_classifier
        self.classification_version = replacement_version
        return True

    def mark_user_active(self):
        """Called from pynput keyboard listener (any thread) on keypress.

        Resets the persistent idle timer instantly so typing always
        interrupts idle without waiting for the next polling tick.
        """
        self._reset_idle_epoch()
        self._last_cursor_pos = None
        self._last_kb_state = None
        self._activity_from_hook = True

    def _notify_ai_classification_applied(self, payload: dict) -> None:
        """Deliver each adopted high-confidence title once per tracker run."""
        callback = self._on_ai_classification_applied
        if callback is None:
            return
        key = (
            str(payload.get('process_name') or '').casefold(),
            str(payload.get('normalized_title') or '').casefold(),
            str(payload.get('category_key') or ''),
        )
        if key in self._delivered_ai_classifications:
            return
        try:
            delivered = callback(dict(payload))
        except Exception:
            return
        if delivered is False:
            return
        self._delivered_ai_classifications[key] = None
        while len(self._delivered_ai_classifications) > 256:
            oldest = next(iter(self._delivered_ai_classifications))
            self._delivered_ai_classifications.pop(oldest, None)
        self._awaiting_activity = False
        self._video_silent_idle = 0.0

    def _reset_idle_epoch(self) -> None:
        """Start a new physical-idle epoch without dropping rewrite ownership."""
        self._persistent_idle = 0.0
        self._idle_corrected = False
        self._provisional_attention.clear()
        self._refresh_rewrite_capacity()

    def _attention_bucket(
        self,
        category_key: str,
        audio_playing: bool,
        work_voice_active: bool = False,
    ) -> str:
        # An observed desktop/taskbar (or no foreground window) is not
        # effective activity, even while the user moves the mouse there.
        if category_key == "idle":
            return "idle"
        if self._persistent_idle <= self.idle_threshold:
            return "engaged"
        if _get_domain(category_key) == "work_study" and work_voice_active:
            return "engaged"
        if category_key == "video" and audio_playing:
            return "passive"
        return "idle"

    @staticmethod
    def _sync_effective(session: ActivitySession) -> None:
        session.effective_seconds = (
            session.engaged_seconds + session.passive_seconds
        )

    @staticmethod
    def _pending_components(pending: dict) -> tuple[float, float, float]:
        return (
            pending.get("engaged_during_grace", 0),
            pending.get("passive_during_grace", 0),
            pending.get("idle_during_grace", 0),
        )

    def _reassign_provisional_owner(self, previous_owner, new_owner) -> None:
        for entry in self._provisional_attention:
            if entry["owner"] is previous_owner:
                entry["owner"] = new_owner

    def _mark_provisional_persisted(self, session: ActivitySession) -> None:
        if self._last_submitted_session_id != session.session_id:
            return
        for entry in self._provisional_attention:
            if entry["owner"] is session:
                entry["persisted"] = True

    def _record_provisional_attention(
        self,
        owner,
        category_key: str,
        audio_playing: bool,
    ) -> None:
        if self._tick_seconds == 0:
            return
        self._provisional_attention.append(
            {
                "owner": owner,
                "seconds": self._tick_seconds,
                "target": (
                    "passive"
                    if category_key == "video" and audio_playing
                    else "idle"
                ),
                "persisted": False,
            }
        )

    @classmethod
    def _move_provisional_entry(cls, entry: dict) -> None:
        owner = entry["owner"]
        seconds = entry["seconds"]
        target = entry["target"]
        if isinstance(owner, dict):
            owner["engaged_during_grace"] -= seconds
            owner[f"{target}_during_grace"] += seconds
            owner["idle_corrected"] = True
            return
        owner.engaged_seconds -= seconds
        setattr(owner, f"{target}_seconds", getattr(owner, f"{target}_seconds") + seconds)
        cls._sync_effective(owner)

    def _retry_attention_rewrites(self) -> bool:
        callback = self._on_session_rewrite
        if callback is None:
            return not self._pending_attention_rewrites
        for session_id, session in list(self._pending_attention_rewrites.items()):
            persisted = callback(session)
            if persisted is False:
                return False
            self._pending_attention_rewrites.pop(session_id, None)
            self._refresh_rewrite_capacity()
        return True

    def _rewrite_owner_ids(self, entries: list[dict]) -> set[str]:
        return {
            entry["owner"].session_id
            for entry in entries
            if entry.get("persisted") and not isinstance(entry["owner"], dict)
        }

    def _refresh_rewrite_capacity(self) -> None:
        reserved_ids = set(self._pending_attention_rewrites)
        reserved_ids.update(self._rewrite_owner_ids(self._provisional_attention))
        self._max_pending_attention_rewrites = max(
            self._requested_rewrite_capacity,
            len(reserved_ids),
        )

    def _can_reserve_rewrites(self, entries: list[dict]) -> bool:
        owner_ids = self._rewrite_owner_ids(entries)
        new_ids = owner_ids.difference(self._pending_attention_rewrites)
        return (
            len(self._pending_attention_rewrites) + len(new_ids)
            <= self._max_pending_attention_rewrites
        )

    def _can_persist_provisional_owner(self, session: ActivitySession) -> bool:
        owns_unconfirmed_attention = any(
            entry["owner"] is session and not entry.get("persisted")
            for entry in self._provisional_attention
        )
        if not owns_unconfirmed_attention:
            return True
        reserved_ids = set(self._pending_attention_rewrites)
        reserved_ids.update(self._rewrite_owner_ids(self._provisional_attention))
        reserved_ids.add(session.session_id)
        return len(reserved_ids) <= self._max_pending_attention_rewrites

    def _enforce_rewrite_backpressure(self) -> None:
        if not self._pending_attention_rewrites and not self._rewrite_backpressured:
            return
        self._retry_attention_rewrites()
        saturated = (
            len(self._pending_attention_rewrites)
            >= self._max_pending_attention_rewrites
        )
        if self._rewrite_backpressured:
            if self._can_reserve_rewrites(self._provisional_attention):
                self._rewrite_backpressured = False
            else:
                saturated = True
        if saturated:
            raise AttentionRewriteBackpressure(
                "attention rewrite capacity exhausted before sampling"
            )

    def _correct_provisional_attention(self) -> bool:
        entries = self._provisional_attention
        if not self._can_reserve_rewrites(entries):
            self._rewrite_backpressured = True
            raise AttentionRewriteBackpressure(
                "attention rewrite capacity exhausted during correction"
            )
        self._provisional_attention = []
        for entry in entries:
            self._move_provisional_entry(entry)
            owner = entry["owner"]
            if entry.get("persisted") and not isinstance(owner, dict):
                self._pending_attention_rewrites[owner.session_id] = owner
        self._refresh_rewrite_capacity()
        self._idle_corrected = True
        return self._retry_attention_rewrites()

    def _credit_pending_to_session(
        self,
        session: ActivitySession,
        pending: dict,
        *,
        transfer_provisional: bool = True,
    ) -> None:
        engaged, passive, idle = self._pending_components(pending)
        session.duration_seconds += engaged + passive + idle
        session.engaged_seconds += engaged
        session.passive_seconds += passive
        session.idle_seconds += idle
        self._sync_effective(session)
        if transfer_provisional:
            self._reassign_provisional_owner(pending, session)

    # ── Tick ────────────────────────────────────────────────────────

    def tick(self, idle_seconds, win_info):
        """Account for one foreground observation.

        Session splitting uses activity domains instead of per-window keys:
          - Same domain (e.g. VS Code → Obsidian) → continues one session
          - Cross-domain (e.g. coding → video) → 30s grace period, then split
        """

        self._enforce_rewrite_backpressure()
        now = datetime.now()
        date_str = now.strftime("%Y-%m-%d")

        # A stalled sampler cannot prove which application owned the missing
        # wall-clock interval.  Split ordinary stalls from longer lock/sleep
        # gaps, but never credit either interval to foreground or idle time.
        elapsed_since_tick = (
            (now - self._last_tick_wall_time).total_seconds()
            if self._last_tick_wall_time is not None
            else 0.0
        )
        monotonic_now = self._monotonic_clock() if self._account_elapsed_time else None
        elapsed = (
            monotonic_now - self._last_tick_monotonic
            if monotonic_now is not None and self._last_tick_monotonic is not None
            else None
        )
        gap_seconds = max(elapsed_since_tick, elapsed or 0)
        system_gap_threshold = max(120, self.idle_threshold * 2)
        sampling_gap_threshold = max(5.0, float(self.sample_interval) * 3.0)
        gap_reason = None
        if elapsed_since_tick < 0:
            gap_reason = "clock_rollback"
        elif gap_seconds > system_gap_threshold:
            gap_reason = "system_gap"
        elif gap_seconds > sampling_gap_threshold:
            gap_reason = "sampling_gap"
        if gap_reason is not None:
            if self._current is not None:
                gap_session = self._current
                original_session_state = (
                    gap_session.end_time,
                    gap_session.switch_reason,
                    gap_session.duration_seconds,
                    gap_session.engaged_seconds,
                    gap_session.passive_seconds,
                    gap_session.effective_seconds,
                    gap_session.idle_seconds,
                )
                original_pending = self._pending_switch
                original_tracker_state = (
                    self._persistent_idle,
                    self._idle_corrected,
                    self._video_silent_idle,
                    self._awaiting_activity,
                    self._last_tick_wall_time,
                )
                if self._pending_switch is not None:
                    self._credit_pending_to_session(
                        gap_session,
                        self._pending_switch,
                        transfer_provisional=False,
                    )
                    self._pending_switch = None
                gap_session.end_time = self._close_observed_interval(gap_session)
                gap_session.switch_reason = gap_reason
                try:
                    persisted = self._emit_session()
                except Exception:
                    (
                        gap_session.end_time,
                        gap_session.switch_reason,
                        gap_session.duration_seconds,
                        gap_session.engaged_seconds,
                        gap_session.passive_seconds,
                        gap_session.effective_seconds,
                        gap_session.idle_seconds,
                    ) = original_session_state
                    (
                        self._persistent_idle,
                        self._idle_corrected,
                        self._video_silent_idle,
                        self._awaiting_activity,
                        self._last_tick_wall_time,
                    ) = original_tracker_state
                    self._current = gap_session
                    self._pending_switch = original_pending
                    raise
                if not persisted:
                    (
                        gap_session.end_time,
                        gap_session.switch_reason,
                        gap_session.duration_seconds,
                        gap_session.engaged_seconds,
                        gap_session.passive_seconds,
                        gap_session.effective_seconds,
                        gap_session.idle_seconds,
                    ) = original_session_state
                    (
                        self._persistent_idle,
                        self._idle_corrected,
                        self._video_silent_idle,
                        self._awaiting_activity,
                        self._last_tick_wall_time,
                    ) = original_tracker_state
                    self._current = gap_session
                    self._pending_switch = original_pending
                    return self._make_snapshot(idle_seconds)
                if original_pending is not None:
                    self._reassign_provisional_owner(
                        original_pending,
                        gap_session,
                    )
                    self._mark_provisional_persisted(gap_session)
            self._pending_switch = None
            self._reset_idle_epoch()
            self._video_silent_idle = 0.0
            self._awaiting_activity = gap_reason == "system_gap"
            self._uncredited_seconds = 0.0
        self._last_tick_wall_time = now
        self._last_tick_monotonic = monotonic_now
        if monotonic_now is None:
            self._tick_seconds = self.sample_interval
        else:
            # Keep fractional elapsed time until the next observation. Storage,
            # attention and report counters all use the same whole seconds.
            span = float(self.sample_interval) if elapsed is None or gap_reason else max(0.0, elapsed)
            credited = self._uncredited_seconds + span
            self._tick_seconds = int(credited)
            self._uncredited_seconds = credited - self._tick_seconds

        # Resolve window info
        if win_info and (win_info.get("process_name") or win_info.get("window_title")):
            process_name = win_info.get("process_name", "")
            exe_path = win_info.get("exe_path", "")
            raw_title = win_info.get("window_title", "")
            hwnd = win_info.get("hwnd")
        else:
            process_name = "system"
            exe_path = ""
            raw_title = "idle/desktop"
            hwnd = None

        # Cache psutil-heavy lookups
        pid = win_info.get("pid") if win_info else None
        if process_name != self._last_process_name or pid != self._last_pid:
            self._last_pid = pid
            self._last_process_name = process_name
            self._last_exe_path = exe_path

        # Classify
        if process_name == "system" or is_shell_desktop_window(
            process_name, (win_info or {}).get("window_class", "")
        ):
            cat_key = "idle"
            cat_name = "空闲"
            active_rule = "interactive_required"
        else:
            if process_name in ("python.exe", "pythonw.exe") and "daylens" in raw_title.lower():
                cat_key = "tools"
                cat_name = "系统工具"
                active_rule = "interactive_required"
            else:
                cat = self.classifier.classify(process_name, raw_title)
                cat_key = cat["category_key"]
                cat_name = cat["category_name"]
                active_rule = cat["active_rule"]

        base_category = cat_key
        ai_decision = None
        high_ai_applied = False
        intelligence = getattr(self, 'intelligence', None)
        if intelligence is not None and cat_key != "idle":
            try:
                prior_active = (self._last_attention_state == 'engaged'
                                and idle_seconds <= self.idle_threshold)
                ai_decision = intelligence.observe(
                    process_name, raw_title, base_category, self.classification_version,
                    active_seconds=self._tick_seconds if prior_active else 0,
                )
                proposed = (ai_decision or {}).get('category')
                decision_source = (ai_decision or {}).get('source')
                explicitly_applied = (ai_decision or {}).get('apply') is True
                legacy_high = ((ai_decision or {}).get('apply') is None
                               and (ai_decision or {}).get('certainty') == 'high')
                # The scheduler owns evidence policy. Legacy high-confidence
                # decisions remain compatible with older tests/state.
                if ((explicitly_applied or legacy_high)
                        and (base_category in ('browser_general', 'other')
                             or decision_source in ('手动', '人工模式'))
                        and (proposed in _AI_APPLIED_CATEGORIES or decision_source in ('手动', '人工模式'))
                        and proposed in getattr(self.classifier, 'categories', {})):
                    category = self.classifier.categories[proposed]
                    cat_key = proposed
                    cat_name = category['display_name']
                    active_rule = category['active_rule']
                    high_ai_applied = (
                        base_category in ('browser_general', 'other')
                        and (ai_decision or {}).get('certainty') == 'high'
                        and decision_source not in ('手动', '人工模式')
                    )
            except Exception:
                ai_decision = None
                high_ai_applied = False
        previous_ai = getattr(self, '_ai_display', {})
        classification_boundary_ready = True
        if (self._current is not None and self._current.process_name == process_name
                and self._current.window_title == raw_title
                and self._current.category_key != cat_key
                and (cat_key != base_category
                     or previous_ai.get('source') in ('AI', '手动', '人工模式'))):
            # This is reclassification of the same page, not a user task switch:
            # bypass cross-group grace, and preserve already recorded counters.
            if not self.finish_current('ai_classification'):
                classification_boundary_ready = False
                cat_key = self._current.category_key
                cat_name = self._current.category_name
                active_rule = self._current.active_rule
        from .classification_result import classification_result
        self._ai_display = classification_result(
            base_category, cat_key, active_rule, ai_decision,
            revision=getattr(intelligence, 'applied_revision', 0), captured_at=now,
            application_type='browser' if process_name.casefold() in
                getattr(self.classifier, 'browser_processes', set()) else 'desktop',
        )

        norm_title = normalize_window_title(process_name, raw_title)
        if high_ai_applied and classification_boundary_ready and cat_key != base_category:
            self._notify_ai_classification_applied({
                'process_name': process_name,
                'window_title': raw_title,
                'normalized_title': norm_title,
                'base_category': base_category,
                'category_key': cat_key,
                'certainty': 'high',
                'source': (ai_decision or {}).get('source') or 'AI',
                'day': date_str,
            })
        new_domain = _get_domain(cat_key)

        if self._current is not None:
            current_domain = _get_domain(self._current.category_key)

            # ── Cross-day ──────────────────────────────────────────
            if self._current.date != date_str:
                if self._pending_switch is not None:
                    self._credit_pending_to_session(
                        self._current,
                        self._pending_switch,
                    )
                    self._pending_switch = None
                self._current.end_time = now
                self._current.switch_reason = "cross_day"
                try:
                    self._emit_session()
                except Exception:
                    self._tick_current(idle_seconds, now, hwnd)
                    raise
                self._pending_switch = None

            # ── Cross-domain ───────────────────────────────────────
            elif current_domain != new_domain:
                switched_immediately = self._handle_cross_domain(
                    now, date_str, new_domain,
                    process_name, exe_path, raw_title, norm_title,
                    cat_key, cat_name, active_rule,
                )
                if switched_immediately:
                    self._tick_current(idle_seconds, now, hwnd)
                self._maybe_flush()
                return self._make_snapshot(idle_seconds)

            # ── Same domain ────────────────────────────────────────
            else:
                if self._pending_switch is not None:
                    cancelled_pending = self._pending_switch
                    self._credit_pending_to_session(
                        self._current,
                        cancelled_pending,
                    )
                    self._video_silent_idle = cancelled_pending.get(
                        "video_silent_idle",
                        0,
                    )
                    self._pending_switch = None

                # A session is an app-level record. Switching from Cursor to
                # Obsidian (even inside the same work domain) must not rewrite
                # the original process/title into one long session.
                app_changed = (
                    process_name.lower() != self._current.process_name.lower()
                    or cat_key != self._current.category_key
                )
                if app_changed:
                    self._current.end_time = now
                    self._current.switch_reason = "app_change"
                    try:
                        self._emit_session()
                    except Exception:
                        self._tick_current(idle_seconds, now, hwnd)
                        raise
                    self._pending_switch = None

                if not app_changed:
                    # For video sessions, detect title changes (e.g. episode switch)
                    # and split into a new session.
                    title_changed = (
                        cat_key == "video" and norm_title
                        and self._current.initial_title
                        and norm_title != self._current.initial_title
                    )
                    if title_changed and not _is_transient_title(norm_title):
                        self._current.end_time = now
                        self._current.switch_reason = "title_change"
                        try:
                            self._emit_session()
                        except Exception:
                            self._tick_current(idle_seconds, now, hwnd)
                            raise
                        self._pending_switch = None
                    else:
                        self._pending_switch = None
                        self._current.process_name = process_name
                        self._current.window_title = raw_title
                        # Don't overwrite title with transient/internal window names
                        if not _is_transient_title(norm_title):
                            self._current.normalized_title = norm_title
                        self._current.category_key = cat_key
                        self._current.category_name = cat_name
                        self._current.active_rule = active_rule

        # If previous session was auto-closed due to entertainment idle,
        # don't create a new session until the user is actually active.
        if self._current is None and self._awaiting_activity:
            cursor_pos = _get_cursor_pos()
            cursor_moved = (
                self._last_cursor_pos is not None
                and cursor_pos != self._last_cursor_pos
            )
            kb_state = _get_keyboard_snapshot()
            kb_changed = (
                self._last_kb_state is not None
                and kb_state != self._last_kb_state
            )
            self._last_cursor_pos = cursor_pos
            self._last_kb_state = kb_state
            if not (self._activity_from_hook or cursor_moved or kb_changed):
                return self._make_snapshot(idle_seconds)
            self._awaiting_activity = False
            self._reset_idle_epoch()
            self._video_silent_idle = 0.0

        # Start new session if needed
        if self._current is None:
            self._pending_switch = None
            self._current = ActivitySession(
                session_id=uuid.uuid4().hex[:12],
                start_time=now,
                end_time=now,
                date=date_str,
                process_name=process_name,
                exe_path=self._last_exe_path,
                window_title=raw_title,
                normalized_title=norm_title,
                category_key=cat_key,
                category_name=cat_name,
                active_rule=active_rule,
                initial_title=norm_title,
                classification_version=self.classification_version,
            )

        self._tick_current(idle_seconds, now, hwnd)
        self._tick_count += 1
        self._maybe_flush()
        return self._make_snapshot(idle_seconds)

    # ── Cross-domain grace period ────────────────────────────────────

    def _handle_cross_domain(self, now, date_str, new_domain,
                             process_name, exe_path, raw_title, norm_title,
                             cat_key, cat_name, active_rule):
        """Grace period before confirming a cross-domain session switch.

        - First detection → start 30s timer, keep ticking current session.
        - Same target domain still active → check timer, confirm if expired.
        - Switched to yet another domain → reset timer to new target.
        - Each grace-period sample is credited to engaged, passive, or idle
          using the pending target's category and audio state.

        Entertainment (video/gaming) is exempt from the grace period —
        the user intentionally opened a video player, no need to wait.
        """
        # Entertainment: switch immediately, no grace period
        if new_domain == "entertainment":
            p = self._pending_switch
            if p is None or p.get("domain") != new_domain:
                if p is not None:
                    self._credit_pending_to_session(self._current, p)
                p = {
                    "domain": new_domain,
                    "since": now,
                    "process_name": process_name,
                    "exe_path": exe_path,
                    "raw_title": raw_title,
                    "norm_title": norm_title,
                    "cat_key": cat_key,
                    "cat_name": cat_name,
                    "active_rule": active_rule,
                    "pid": self._last_pid,
                    "engaged_during_grace": 0,
                    "passive_during_grace": 0,
                    "idle_during_grace": 0,
                    "video_silent_idle": 0,
                    "idle_corrected": False,
                }
                self._pending_switch = p
                self._reset_idle_epoch()
                self._last_cursor_pos = None
                self._last_kb_state = None
            else:
                p.update(
                    {
                        "process_name": process_name,
                        "exe_path": exe_path,
                        "raw_title": raw_title,
                        "norm_title": norm_title,
                        "cat_key": cat_key,
                        "cat_name": cat_name,
                        "active_rule": active_rule,
                        "pid": self._last_pid,
                    }
                )

            self._current.end_time = p["since"]
            self._current.switch_reason = "domain_change"
            try:
                persisted = self._emit_session()
            except Exception:
                self._tick_grace_current(now)
                raise
            if not persisted:
                self._tick_grace_current(now)
                return False

            engaged, passive, idle = self._pending_components(p)
            pending_duration = engaged + passive + idle
            if pending_duration == 0:
                self._reset_idle_epoch()
                self._last_cursor_pos = None
                self._last_kb_state = None
            self._video_silent_idle = p.get("video_silent_idle", 0)
            self._current = ActivitySession(
                session_id=uuid.uuid4().hex[:12],
                start_time=p["since"],
                end_time=now,
                date=date_str,
                process_name=p["process_name"],
                exe_path=p["exe_path"],
                window_title=p["raw_title"],
                normalized_title=p["norm_title"],
                category_key=p["cat_key"],
                category_name=p["cat_name"],
                active_rule=p["active_rule"],
                duration_seconds=pending_duration,
                effective_seconds=engaged + passive,
                idle_seconds=idle,
                initial_title=p["norm_title"],
                engaged_seconds=engaged,
                passive_seconds=passive,
                classification_version=self.classification_version,
            )
            self._reassign_provisional_owner(p, self._current)
            self._pending_switch = None
            return True

        if self._pending_switch is None or self._pending_switch["domain"] != new_domain:
            if self._pending_switch is not None:
                self._credit_pending_to_session(
                    self._current,
                    self._pending_switch,
                )
            self._pending_switch = {
                "domain": new_domain,
                "since": now,
                "process_name": process_name,
                "exe_path": exe_path,
                "raw_title": raw_title,
                "norm_title": norm_title,
                "cat_key": cat_key,
                "cat_name": cat_name,
                "active_rule": active_rule,
                "pid": self._last_pid,
                "engaged_during_grace": 0,
                "passive_during_grace": 0,
                "idle_during_grace": 0,
                "video_silent_idle": 0,
                "idle_corrected": self._idle_corrected,
            }
            self._tick_grace_current(now)
            return False

        # Always tick first so every second is accounted correctly
        self._tick_grace_current(now)
        elapsed = (now - self._pending_switch["since"]).total_seconds()
        if elapsed < self.cross_group_grace:
            return False

        # ── Grace period expired → confirm switch ──────────────────
        p = self._pending_switch
        self._current.end_time = p["since"]
        self._current.switch_reason = "domain_change"
        if not self._emit_session():
            return False

        engaged, passive, idle = self._pending_components(p)
        pending_duration = engaged + passive + idle
        self._current = ActivitySession(
            session_id=uuid.uuid4().hex[:12],
            start_time=p["since"],   # backdate to switch point
            end_time=now,
            date=date_str,
            process_name=p["process_name"],
            exe_path=p["exe_path"],
            window_title=p["raw_title"],
            normalized_title=p["norm_title"],
            category_key=p["cat_key"],
            category_name=p["cat_name"],
            active_rule=p["active_rule"],
            duration_seconds=pending_duration,
            effective_seconds=engaged + passive,
            idle_seconds=idle,
            initial_title=p["norm_title"],
            engaged_seconds=engaged,
            passive_seconds=passive,
            classification_version=self.classification_version,
        )
        self._reassign_provisional_owner(p, self._current)
        self._pending_switch = None
        self._video_silent_idle = p.get("video_silent_idle", 0)
        return False

    def _maybe_flush(self):
        """Persist the current session after real monotonic time has elapsed."""
        now = self._monotonic_clock()
        if now - self._last_flush_at < self.flush_interval:
            return
        self._last_flush_at = now
        session = self._current
        if self._on_flush and session is not None and self._should_persist(session):
            if self._on_flush(session) is not False:
                self._last_submitted_session_id = session.session_id

    def _reset_sample_timing(self) -> None:
        self._last_tick_wall_time = None
        self._last_tick_monotonic = None
        self._uncredited_seconds = 0.0

    def _close_observed_interval(self, session: ActivitySession) -> datetime:
        return max(session.start_time, session.end_time, self._last_tick_wall_time or session.end_time)

    def _tick_grace_current(self, now):
        """Tick the current session during cross-domain grace period,
        crediting exactly one attention bucket from actual activity.
        """
        cursor_pos = _get_cursor_pos()
        cursor_moved = (
            self._last_cursor_pos is not None
            and cursor_pos != self._last_cursor_pos
        )
        kb_state = _get_keyboard_snapshot()
        kb_changed = (
            self._last_kb_state is not None
            and kb_state != self._last_kb_state
        )
        self._last_cursor_pos = cursor_pos
        self._last_kb_state = kb_state

        active = self._activity_from_hook or cursor_moved or kb_changed
        self._activity_from_hook = False

        p = self._pending_switch
        if p is None:
            return

        audio_playing = self._is_audio_playing(
            p.get("cat_key", ""),
            p.get("pid", self._last_pid),
            p.get("process_name", ""),
            p.get("raw_title", ""),
        )
        work_voice_active = self._is_work_voice_active(
            p.get("cat_key", ""),
            p.get("pid", self._last_pid),
            p.get("exe_path", ""),
        )
        if active:
            self._reset_idle_epoch()
            p["idle_corrected"] = False
        else:
            self._persistent_idle += self._tick_seconds

        bucket = self._attention_bucket(
            p.get("cat_key", ""),
            audio_playing,
            work_voice_active,
        )
        self._last_attention_state = bucket
        p[f"{bucket}_during_grace"] += self._tick_seconds
        if not active and bucket == "engaged" and not work_voice_active:
            self._record_provisional_attention(
                p,
                p.get("cat_key", ""),
                audio_playing,
            )

        if p.get("cat_key") == "video" and not active and not audio_playing:
            p["video_silent_idle"] = (
                p.get("video_silent_idle", 0) + self._tick_seconds
            )
        else:
            p["video_silent_idle"] = 0

        correction_attempted = False
        if (
            self._persistent_idle > self.idle_threshold
            and not p.get("idle_corrected", False)
        ):
            p["idle_corrected"] = True
            correction_attempted = True
            try:
                self._correct_provisional_attention()
            except AttentionRewriteBackpressure:
                p["idle_corrected"] = False
                raise
        if not correction_attempted:
            self._retry_attention_rewrites()

    # ── Internals ──────────────────────────────────────────────────

    def _is_audio_playing(self, category_key, pid, process_name, window_title):
        detector = self._audio_detector
        if category_key != "video" or detector is None:
            return False
        if (process_name or "").casefold() == "qqlive.exe" and not (window_title or "").strip():
            # An untitled Tencent window can just be the app shell. Neither
            # global audio nor a failed query establishes that it is playing.
            # A failed session write can leave Tencent as the current session
            # after a different process has already become the foreground.
            if (self._last_process_name or "").casefold() != "qqlive.exe":
                return False
            observe = getattr(detector, "observe_playback", None)
            if not callable(observe):
                return False
            evidence = observe(pid)
            return evidence.state == PlaybackState.PLAYING and evidence.source == "target_peak"
        return detector.is_playing(pid)

    def _is_work_voice_active(self, category_key, pid, exe_path) -> bool:
        if _get_domain(category_key) != "work_study":
            return False
        detector = self._audio_detector
        check_voice = getattr(detector, "is_voice_active", None)
        if not callable(check_voice):
            return False
        try:
            return bool(check_voice(pid, exe_path or ""))
        except Exception:
            return False

    def _tick_current(self, idle_seconds, now, hwnd=None):
        if self._current is None:
            return
        self._current.end_time = now
        self._current.duration_seconds += self._tick_seconds

        # ── Cursor / keyboard tracking ─────────────────────────────────
        # Only cursor movement and real keystrokes count as user activity.
        # Window handle changes are NOT used — system popups, notifications,
        # and background processes can shift hwnd without user input.
        cursor_pos = _get_cursor_pos()
        cursor_moved = (
            self._last_cursor_pos is not None
            and cursor_pos != self._last_cursor_pos
        )
        kb_state = _get_keyboard_snapshot()
        kb_changed = (
            self._last_kb_state is not None
            and kb_state != self._last_kb_state
        )
        self._last_cursor_pos = cursor_pos
        self._last_kb_state = kb_state

        active = self._activity_from_hook or cursor_moved or kb_changed
        if active:
            self._reset_idle_epoch()
            self._activity_from_hook = False
        else:
            self._persistent_idle += self._tick_seconds

        # Audio can make an idle video sample passive, but never resets the
        # keyboard/mouse idle clock or makes a non-video sample effective.
        audio_playing = self._is_audio_playing(
            self._current.category_key,
            self._last_pid,
            self._current.process_name,
            self._current.window_title,
        )
        work_voice_active = self._is_work_voice_active(
            self._current.category_key,
            self._last_pid,
            self._current.exe_path,
        )
        bucket = self._attention_bucket(
            self._current.category_key,
            audio_playing,
            work_voice_active,
        )
        self._last_attention_state = bucket
        if bucket == "engaged":
            self._current.engaged_seconds += self._tick_seconds
        elif bucket == "passive":
            self._current.passive_seconds += self._tick_seconds
        else:
            self._current.idle_seconds += self._tick_seconds
        if not active and bucket == "engaged" and not work_voice_active:
            self._record_provisional_attention(
                self._current,
                self._current.category_key,
                audio_playing,
            )

        correction_attempted = False
        if self._persistent_idle > self.idle_threshold and not self._idle_corrected:
            correction_attempted = True
            self._correct_provisional_attention()

        self._sync_effective(self._current)

        if self._current.category_key == "video" and not active and not audio_playing:
            self._video_silent_idle += self._tick_seconds
        else:
            self._video_silent_idle = 0.0

        if (
            self._current.category_key == "video"
            and self._video_silent_idle > self.entertainment_idle_threshold
        ):
            session = self._current
            original_state = (
                session.end_time,
                session.duration_seconds,
                session.engaged_seconds,
                session.passive_seconds,
                session.effective_seconds,
                session.idle_seconds,
                session.switch_reason,
                self._video_silent_idle,
            )
            trailing = min(
                self._video_silent_idle,
                session.duration_seconds,
            )
            session.end_time = max(session.start_time, now - timedelta(seconds=trailing))
            session.duration_seconds -= trailing

            idle_trim = min(trailing, session.idle_seconds)
            session.idle_seconds -= idle_trim
            remaining_trim = trailing - idle_trim
            engaged_trim = min(remaining_trim, session.engaged_seconds)
            session.engaged_seconds -= engaged_trim
            self._sync_effective(session)

            session.switch_reason = "entertainment_idle"
            try:
                persisted = self._emit_session()
            except Exception:
                (
                    session.end_time,
                    session.duration_seconds,
                    session.engaged_seconds,
                    session.passive_seconds,
                    session.effective_seconds,
                    session.idle_seconds,
                    session.switch_reason,
                    self._video_silent_idle,
                ) = original_state
                raise
            if not persisted:
                (
                    session.end_time,
                    session.duration_seconds,
                    session.engaged_seconds,
                    session.passive_seconds,
                    session.effective_seconds,
                    session.idle_seconds,
                    session.switch_reason,
                    self._video_silent_idle,
                ) = original_state
                return
            self._awaiting_activity = True
            self._last_attention_state = "idle"
            self._video_silent_idle = 0.0
            self._provisional_attention.clear()
            self._refresh_rewrite_capacity()
        if not correction_attempted:
            self._retry_attention_rewrites()

    def _should_persist(self, session: ActivitySession) -> bool:
        return (session.duration_seconds >= self.min_session
                or session._db_row_id > 0
                or session.session_id == self._last_submitted_session_id)

    def _emit_session(self):
        if self._current is None:
            return True
        session = self._current
        if not self._should_persist(session):
            self._provisional_attention = [
                entry for entry in self._provisional_attention if entry["owner"] is not session
            ]
            self._current = None
            self._refresh_rewrite_capacity()
            return True
        if not self._can_persist_provisional_owner(session):
            self._rewrite_backpressured = True
            raise AttentionRewriteBackpressure(
                "attention rewrite capacity exhausted before session boundary"
            )
        if self._on_session_end:
            persisted = self._on_session_end(session)
            if persisted is False:
                return False
            self._last_submitted_session_id = session.session_id
            self._mark_provisional_persisted(session)
        self._current = None
        return True

    def _make_snapshot(self, idle_seconds):
        """Build a UI-compatible snapshot dict for the sample_updated signal.

        When a cross-domain switch is pending (grace period), display
        the pending target's category so the real-time monitor reflects
        what the user is actually doing right now. Session persistence
        still waits for the grace period to complete.
        """
        s = self._current
        p = self._pending_switch

        if s:
            cat_key = s.category_key or ""
            cat_name = s.category_name or ""
        else:
            cat_key = ""
            cat_name = ""

        # Use pending switch target for real-time display
        if p:
            cat_key = p.get("cat_key", cat_key)
            cat_name = p.get("cat_name", cat_name)

        active_rule = (
            p.get("active_rule", s.active_rule if s else "")
            if p else (s.active_rule if s else "")
        )
        process_name = p.get("process_name", "") if p else (s.process_name if s else "")
        window_title = p.get("raw_title", "") if p else (s.window_title if s else "")
        audio_playing = self._is_audio_playing(
            cat_key,
            p.get("pid", self._last_pid) if p else self._last_pid,
            process_name,
            window_title,
        )
        bucket = self._last_attention_state
        is_eff = bucket in {"engaged", "passive"}
        if s is None and not p:
            audio_playing = False
            is_eff = False
            bucket = "idle"

        return {
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "date": s.date if s else datetime.now().strftime("%Y-%m-%d"),
            "session_id": s.session_id if s else "",
            "process_name": process_name,
            "exe_path": (p.get("exe_path", s.exe_path if s else "") if p else (s.exe_path if s else "")),
            "window_title": window_title,
            "normalized_title": (p.get("norm_title", s.normalized_title if s else "") if p else (s.normalized_title if s else "")),
            "category_key": cat_key,
            "category_name": cat_name,
            "classification_detail": dict(getattr(self, '_ai_display', {})),
            "active_rule": active_rule,
            "duration_seconds": s.duration_seconds if s else 0,
            "effective_seconds": s.effective_seconds if s else 0,
            "engaged_seconds": s.engaged_seconds if s else 0,
            "passive_seconds": s.passive_seconds if s else 0,
            "idle_seconds": idle_seconds,
            "session_idle_seconds": s.idle_seconds if s else 0,
            "persistent_idle": self._persistent_idle,
            "audio_playing": audio_playing,
            "attention_state": bucket,
            "metric_version": s.metric_version if s else "attention-v1",
            "classification_version": (
                s.classification_version if s else self.classification_version
            ),
            "is_user_active": (
                cat_key != "idle" and self._persistent_idle <= self.idle_threshold
            ),
            "is_effective": is_eff,
            "pending_switch_domain": self._pending_switch["domain"] if self._pending_switch else None,
            "pending_switch_elapsed": (
                int((datetime.now() - self._pending_switch["since"]).total_seconds())
                if self._pending_switch else 0
            ),
        }
