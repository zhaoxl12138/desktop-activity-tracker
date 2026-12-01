"""Keep the user's pause decision across process and worker restarts."""

import json
import logging
from pathlib import Path

from .. import get_data_dir
from .intelligence_state import atomic_json


RECORDING_PREFERENCE_FILE = "recording-preference.json"
LOGGER = logging.getLogger(__name__)


class RecordingPreference:
    def __init__(self, path: Path | None = None):
        self.path = Path(get_data_dir()) / RECORDING_PREFERENCE_FILE if path is None else Path(path)

    def is_paused(self) -> bool:
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(state, dict) or type(state.get("paused")) is not bool:
                raise ValueError("Invalid recording preference")
            return state["paused"]
        except FileNotFoundError:
            return False
        except (OSError, ValueError):
            LOGGER.warning("Unable to read the recording preference; starting paused", exc_info=True)
            return True

    def save(self, paused: bool) -> None:
        atomic_json(self.path, {"paused": paused})
