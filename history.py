"""Rolling log of what you dictated.

Two jobs. First, re-use: a phrase that got pasted into the wrong window is
otherwise gone, and re-dictating it is the most common thing users do. Second,
it gives the self-learning correction map (`vocabulary.learn`) more than one
shot — previously only the single most recent phrase could ever be corrected.

Stored as plain JSON next to the other app data; capped so it never grows
without bound. Disabled entirely when `keep_history` is off.
"""

import json
import logging
import os
import time
from pathlib import Path

logger = logging.getLogger(__name__)

HISTORY_PATH = Path(os.environ.get("APPDATA", Path.home())) / "voice-assistant" / "history.json"

MAX_ENTRIES = 50


class History:
    def __init__(self, config=None):
        self._config = config
        self._entries: list[dict] = []
        self.load()

    # ------------------------------------------------------------------ #
    # Persistence
    # ------------------------------------------------------------------ #

    def load(self) -> None:
        if HISTORY_PATH.exists():
            try:
                with open(HISTORY_PATH, encoding="utf-8") as f:
                    data = json.load(f)
                self._entries = [e for e in data if isinstance(e, dict) and e.get("text")]
                return
            except (json.JSONDecodeError, OSError, TypeError):
                logger.warning("history.json unreadable — starting fresh")
        self._entries = []

    def save(self) -> None:
        try:
            HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = HISTORY_PATH.with_suffix(".json.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._entries, f, indent=2, ensure_ascii=False)
            os.replace(tmp, HISTORY_PATH)
        except OSError as e:
            logger.warning("Could not save history: %s", e)

    # ------------------------------------------------------------------ #
    # API
    # ------------------------------------------------------------------ #

    def enabled(self) -> bool:
        return bool(self._config.get("keep_history")) if self._config else True

    def add(self, text: str) -> None:
        text = (text or "").strip()
        if not text or not self.enabled():
            return
        self._entries.insert(0, {"ts": time.time(), "text": text})
        del self._entries[MAX_ENTRIES:]
        self.save()

    def entries(self) -> list[dict]:
        return list(self._entries)

    def latest(self) -> str:
        return self._entries[0]["text"] if self._entries else ""

    def replace(self, index: int, text: str) -> None:
        if 0 <= index < len(self._entries):
            self._entries[index]["text"] = text
            self.save()

    def remove(self, index: int) -> None:
        if 0 <= index < len(self._entries):
            del self._entries[index]
            self.save()

    def clear(self) -> None:
        self._entries = []
        self.save()
