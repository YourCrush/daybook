"""The transcriber interface. Engines are swappable in Settings."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

import numpy as np


@dataclass
class Word:
    text: str
    start: float
    end: float


@dataclass
class Transcript:
    text: str
    words: list[Word] = field(default_factory=list)
    language: str | None = None


class Transcriber(Protocol):
    name: str

    def transcribe(self, samples: np.ndarray, language: str | None) -> Transcript:
        """samples: float32 mono at 16 kHz."""
        ...

    def status(self) -> dict:
        """{'loaded': bool, 'device': str | None, ...} for the sidebar."""
        ...

    def unload(self) -> None: ...


def segments_from_words(words: list[Word], text: str, max_chars: int = 320) -> list[dict]:
    """Group words into sentence-sized segments with start/end times.

    Falls back to one segment for the whole text when there are no timings.
    """
    if not words:
        return [{"text": text.strip(), "start_s": None, "end_s": None}] if text.strip() else []
    segments: list[dict] = []
    current: list[Word] = []
    for w in words:
        current.append(w)
        joined = " ".join(x.text for x in current)
        ends_sentence = w.text.rstrip().endswith((".", "?", "!", "。", "？", "！"))
        if (ends_sentence and len(joined) >= 60) or len(joined) >= max_chars:
            segments.append(_segment(current))
            current = []
    if current:
        segments.append(_segment(current))
    return segments


def _segment(words: list[Word]) -> dict:
    return {
        "text": " ".join(w.text for w in words).strip(),
        "start_s": round(words[0].start, 2),
        "end_s": round(words[-1].end, 2),
    }
