"""Where Daybook keeps its data, and the user's settings.

Settings live in ``<data folder>/settings.json``. The Claude API key is not a
setting: it is kept in the system's credential store (see ``credentials.py``).
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

DATA_DIR_ENV = "DAYBOOK_DATA_DIR"

# Claude models are configurable per task. Everything defaults to the current
# Opus; cheaper models can be chosen in Settings.
DEFAULT_MODEL = "claude-opus-5-5"
LONG_ENTRY_MINUTES = 3


def default_data_dir() -> Path:
    override = os.environ.get(DATA_DIR_ENV)
    if override:
        return Path(override).expanduser().resolve()
    return Path.home() / "Daybook"


class ModelSettings(BaseModel):
    correction: str = DEFAULT_MODEL
    understanding: str = DEFAULT_MODEL
    topics: str = DEFAULT_MODEL
    chat: str = DEFAULT_MODEL
    rollups: str = DEFAULT_MODEL


class RollupSchedule(BaseModel):
    # All off by default: a rollup is a billed Claude request, so nothing is
    # written on a schedule until you turn it on. You can always write one by hand.
    daily: bool = False  # written at 9 PM
    weekly: bool = False  # Sunday at 8 PM, for Monday to Sunday
    monthly: bool = False  # on the 1st, for the month before


class BackupSettings(BaseModel):
    folder: str | None = None
    every: Literal["off", "daily", "weekly"] = "off"
    # 0 keeps every backup. Otherwise the oldest Daybook backups in the folder
    # beyond this many are removed after each new one.
    keep: int = Field(default=0, ge=0, le=365)
    include_audio: bool = True



class Settings(BaseModel):
    # Name (or index, as text) of the input device; None means the system default.
    microphone: str | None = None
    transcriber: Literal["cohere-transcribe-2", "cohere-transcribe-2-nano", "fake"] = (
        "cohere-transcribe-2"
    )
    # Language hint for transcription; None lets the model detect it.
    language: str | None = "en"
    # Local embedding model for "similar meaning" search; "fake" is for tests.
    embedder: Literal["qwen3-embedding-0.6b", "fake"] = "qwen3-embedding-0.6b"
    # Free GPU memory when the transcription model has been idle this long.
    unload_after_minutes: int = Field(default=5, ge=1, le=240)
    audio_retention_days: int = Field(default=60, ge=1, le=3650)
    # 0 = strongly prefer existing topics, 100 = create new ones freely.
    topic_strictness: int = Field(default=35, ge=0, le=100)
    models: ModelSettings = ModelSettings()
    # Follow-up questions after an entry is filed: never, always, or only for
    # entries at least LONG_ENTRY_MINUTES long.
    followups: Literal["off", "on", "long"] = "on"
    rollups: RollupSchedule = RollupSchedule()
    backup: BackupSettings = BackupSettings()
    # Start and stop recording from anywhere (Ctrl+Option+D on a Mac).
    hotkey: Literal["off", "ctrl+alt+d", "ctrl+alt+r", "ctrl+shift+space"] = "ctrl+alt+d"
    # Closing the window keeps Daybook running in the tray (Windows), so the
    # hotkey and scheduled jobs keep working. Quit from the tray menu.
    keep_running_in_tray: bool = True
    # Read follow-up questions aloud with the computer's built-in voice.
    speak_questions: bool = True
    # The Claude API endpoint. Set explicitly so an inherited environment
    # variable can never silently redirect Daybook's requests elsewhere.
    anthropic_base_url: str = "https://api.anthropic.com"


class Paths:
    def __init__(self, root: Path):
        self.root = root
        self.db = root / "daybook.db"
        self.audio = root / "audio"
        self.notes = root / "notes"
        self.trash = root / "trash"
        self.logs = root / "logs"
        self.settings = root / "settings.json"
        self.tmp = root / "tmp"

    def ensure(self) -> None:
        for d in (self.root, self.audio, self.notes, self.trash, self.logs, self.tmp):
            d.mkdir(parents=True, exist_ok=True)


class SettingsStore:
    """Loads and saves settings.json. Thread-safe."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._settings = self._load()

    def _load(self) -> Settings:
        if self.path.exists():
            try:
                return Settings.model_validate_json(self.path.read_text(encoding="utf-8"))
            except ValueError:
                # Keep the unreadable file for inspection rather than overwriting it.
                self.path.rename(self.path.with_suffix(".json.unreadable"))
        return Settings()

    def get(self) -> Settings:
        with self._lock:
            return self._settings.model_copy(deep=True)

    def update(self, patch: dict) -> Settings:
        with self._lock:
            merged = self._settings.model_dump()
            for key, value in patch.items():
                if isinstance(value, dict) and isinstance(merged.get(key), dict):
                    merged[key] = {**merged[key], **value}
                else:
                    merged[key] = value
            self._settings = Settings.model_validate(merged)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self._settings.model_dump(), indent=2), encoding="utf-8")
            tmp.replace(self.path)
            return self._settings.model_copy(deep=True)
