"""Cohere Transcribe 2 via Hugging Face Transformers, on the local GPU.

Model card: https://huggingface.co/CohereLabs/cohere-transcribe-2.0
The model loads on first use and unloads after an idle period so the GPU is
free for other work.
"""

from __future__ import annotations

import gc
import logging
import threading
import time

import numpy as np

from .base import Transcript, Word

log = logging.getLogger(__name__)

MODEL_IDS = {
    "cohere-transcribe-2": "CohereLabs/cohere-transcribe-2.0",
    "cohere-transcribe-2-nano": "CohereLabs/cohere-transcribe-2.0-nano",
}
SUPPORTED_LANGUAGES = {"ar", "de", "el", "en", "es", "fr", "it", "ja", "ko", "nl", "pl", "pt", "vi", "zh"}


class CohereTranscriber:
    def __init__(self, variant: str = "cohere-transcribe-2", unload_after_s: float = 300):
        self.name = variant
        self.model_id = MODEL_IDS[variant]
        self.unload_after_s = unload_after_s
        self._lock = threading.RLock()
        self._model = None
        self._processor = None
        self._device: str | None = None
        self._last_used = 0.0
        self._loading = False
        self._watchdog = threading.Thread(target=self._idle_unloader, daemon=True)
        self._watchdog.start()

    # ---- lifecycle -----------------------------------------------------

    def _load(self) -> None:
        if self._model is not None:
            return
        import torch
        from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

        self._loading = True
        try:
            t0 = time.monotonic()
            self._device = "cuda" if torch.cuda.is_available() else "cpu"
            dtype = torch.bfloat16 if self._device == "cuda" else torch.float32
            self._processor = AutoProcessor.from_pretrained(self.model_id)
            self._model = AutoModelForSpeechSeq2Seq.from_pretrained(self.model_id, dtype=dtype)
            self._model.to(self._device)
            self._model.eval()
            log.info("Loaded %s on %s in %.1fs", self.model_id, self._device, time.monotonic() - t0)
        finally:
            self._loading = False

    def unload(self) -> None:
        with self._lock:
            if self._model is None:
                return
            self._model = None
            self._processor = None
            gc.collect()
            try:
                import torch

                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except ImportError:
                pass
            log.info("Unloaded %s", self.model_id)

    def _idle_unloader(self) -> None:
        while True:
            time.sleep(15)
            if self._model is None:
                continue
            # Takes the lock, so it waits for any transcription in progress,
            # then re-checks the idle time before unloading.
            with self._lock:
                if time.monotonic() - self._last_used > self.unload_after_s:
                    self.unload()

    def status(self) -> dict:
        return {
            "engine": self.name,
            "loaded": self._model is not None,
            "loading": self._loading,
            "device": self._device,
        }

    # ---- work ----------------------------------------------------------

    def transcribe(self, samples: np.ndarray, language: str | None) -> Transcript:
        import torch

        if language not in SUPPORTED_LANGUAGES:
            language = None
        with self._lock:
            self._load()
            self._last_used = time.monotonic()
            model, processor = self._model, self._processor
            inputs = processor.apply_transcription_request(
                samples, language=language, transcript_mode="clean"
            ).to(model.device, dtype=model.dtype)
            with torch.inference_mode():
                outputs = model.generate(**inputs, return_alignment_logits=True)
            chunk_index = inputs.get("audio_chunk_index")
            texts = processor.decode(
                outputs.sequences, skip_special_tokens=True, audio_chunk_index=chunk_index
            )
            text = texts[0] if isinstance(texts, list) else texts
            words: list[Word] = []
            try:
                aligned = processor.align_word_timestamps(
                    [text],
                    outputs.alignment_logits,
                    inputs["attention_mask"],
                    language=language,
                    audio_chunk_index=chunk_index,
                )
                first = aligned[0] if isinstance(aligned, list) else aligned
                for chunk in first.get("chunks", []):
                    start, end = chunk["timestamp"]
                    words.append(Word(chunk["text"], float(start), float(end)))
            except Exception:  # timings are a nice-to-have; keep the text
                log.exception("Word timing failed; keeping the transcript without timings")
            self._last_used = time.monotonic()
            return Transcript(text=text.strip(), words=words, language=language)
