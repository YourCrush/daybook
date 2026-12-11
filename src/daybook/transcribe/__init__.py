"""Transcription engines."""

from __future__ import annotations

import numpy as np

from .base import Transcriber, Transcript, Word, segments_from_words

__all__ = ["Transcriber", "Transcript", "Word", "make_transcriber", "segments_from_words"]


class FakeTranscriber:
    """Returns a fixed transcript. For tests and for trying the UI without a GPU."""

    name = "fake"

    def __init__(self, text: str | None = None):
        self.text = text or (
            "Okay, quick note. I finished the north wind export checklist and sent it to Priya. "
            "I still need to call the dentist about Thursday. Feeling pretty good today."
        )

    def transcribe(self, samples: np.ndarray, language: str | None) -> Transcript:
        duration = max(samples.size / 16_000, 1.0)
        tokens = self.text.split()
        step = duration / len(tokens)
        words = [Word(t, round(i * step, 2), round((i + 1) * step, 2)) for i, t in enumerate(tokens)]
        return Transcript(text=self.text, words=words, language=language or "en")

    def status(self) -> dict:
        return {"engine": "fake", "loaded": True, "loading": False, "device": None}

    def unload(self) -> None:
        pass


def make_transcriber(engine: str, unload_after_minutes: int) -> Transcriber:
    if engine == "fake":
        return FakeTranscriber()
    from .cohere import CohereTranscriber

    return CohereTranscriber(engine, unload_after_s=unload_after_minutes * 60)
