"""Where Daybook keeps its data, and the user's settings.

Settings live in ``<data folder>/settings.json``. The Claude API key is not a
setting: it is kept in the system's credential store (see ``credentials.py``).
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator

log = logging.getLogger(__name__)

DATA_DIR_ENV = "DAYBOOK_DATA_DIR"
CLAUDE_URL = "https://api.anthropic.com"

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



def allowed_claude_url(url) -> bool:
    """Anthropic's API, or an address on this computer."""
    if not isinstance(url, str):
        return False
    if url.rstrip("/") == CLAUDE_URL:
        return True
    try:
        parts = urlsplit(url)
        host = parts.hostname
        parts.port  # noqa: B018 - raises on a malformed port
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and host in ("127.0.0.1", "localhost", "::1") and not parts.username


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
    # What writes the summaries, topics, to-dos, chat answers and rollups: Claude
    # (the default) or an open-source model on this computer. Daybook never
    # switches between them by itself.
    ai: Literal["claude", "local"] = "claude"
    local_model: Literal["gemma-4-e4b", "gemma-4-12b", "gemma-4-26b"] = "gemma-4-12b"
    models: ModelSettings = ModelSettings()
    # Follow-up questions after an entry is filed: never, always, or only for
    # entries at least LONG_ENTRY_MINUTES long.
    followups: Literal["off", "on", "long"] = "on"
    rollups: RollupSchedule = RollupSchedule()
    backup: BackupSettings = BackupSettings()
    # Start and stop recording from anywhere (Ctrl+Option+D on a Mac).
    hotkey: Literal["off", "ctrl+alt+d", "ctrl+alt+r", "ctrl+shift+space"] = "ctrl+alt+d"
    # Closing the window quits Daybook. Turned on, closing hides it to the tray
    # instead (Windows), so the shortcut and scheduled jobs keep working; quit
    # from the tray menu. (Replaces keep_running_in_tray, which defaulted to on;
    # the old key is ignored so everyone starts from quitting.)
    close_to_tray: bool = False
    # Read follow-up questions aloud with the computer's built-in voice.
    speak_questions: bool = True
    # The Claude API endpoint. Set explicitly so an inherited environment
    # variable can never silently redirect Daybook's requests elsewhere.
    # Only Anthropic's own address or one on this computer (the demo and tests
    # point at a dead local port) is accepted: the API key travels with every
    # request, so a settings file from a backup must never be able to send it
    # anywhere else.
    anthropic_base_url: str = CLAUDE_URL

    @field_validator("anthropic_base_url", mode="before")
    @classmethod
    def _only_anthropic_or_local(cls, v):
        if allowed_claude_url(v):
            return str(v).rstrip("/")
        log.warning("Ignoring anthropic_base_url %r; using %s", v, CLAUDE_URL)
        return CLAUDE_URL


def contained(base: Path, rel: str | None, suffixes: tuple[str, ...] | None = None) -> Path | None:
    """``base / rel`` if it stays inside ``base`` (and has one of ``suffixes``), else None.

    Paths read from the database go through this before Daybook reads, serves or
    deletes the file: a tampered or restored database must never be able to point
    at a file elsewhere on the computer.
    """
    if not rel:
        return None
    root = base.resolve()
    target = (root / rel).resolve()
    if target == root or root not in target.parents:
        log.warning("Refusing a stored path outside %s: %r", base, rel)
        return None
    if suffixes is not None and target.suffix.lower() not in suffixes:
        log.warning("Refusing a stored path with an unexpected type: %r", rel)
        return None
    return target


AUDIO_SUFFIXES = (".ogg", ".m4a", ".mp3", ".wav")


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
        # The optional local language model. Not part of backups.
        self.local_ai = root / "local-ai"

    def audio_file(self, rel: str | None) -> Path | None:
        """A stored audio path (relative to the data folder), if it's inside audio/."""
        if not rel:
            return None
        target = contained(self.root, rel, AUDIO_SUFFIXES)
        if target is None or self.audio.resolve() not in target.parents:
            return None
        return target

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
            text = self.path.read_text(encoding="utf-8", errors="replace")
            try:
                return Settings.model_validate_json(text)
            except ValueError:
                # Keep the unreadable file for inspection rather than overwriting it.
                self.path.replace(self.path.with_suffix(".json.unreadable"))
                # Back to the defaults, except that someone who chose to keep
                # everything on this computer must not end up using Claude.
                if re.search(r'"ai"\s*:\s*"local"', text):
                    return Settings(ai="local")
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
