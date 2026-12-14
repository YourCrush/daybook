"""Text embeddings for "similar meaning" search, computed locally on the GPU.

The model (Qwen3-Embedding-0.6B, about 1.2 GB of GPU memory) loads on first use
and unloads after a few idle minutes, like the transcriber.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
from typing import Protocol

import numpy as np

from .models import EMBEDDING_MODEL, MODELS, load_pretrained

log = logging.getLogger(__name__)

QUERY_TASK = "Given a question or keywords, find passages from a personal voice journal that answer or relate to it"


class Embedder(Protocol):
    name: str
    dim: int
    min_score: float     # cosine similarity that counts as "similar meaning"
    score_window: float  # and how far below the best hit a result may be

    def embed_documents(self, texts: list[str]) -> np.ndarray: ...
    def embed_query(self, text: str) -> np.ndarray: ...
    def unload(self) -> None: ...


class QwenEmbedder:
    """Qwen3-Embedding: last-token pooling, L2-normalized, instruction-prefixed queries."""

    def __init__(self, unload_after_s: float = 300, batch_size: int = 16):
        self.ref = MODELS[EMBEDDING_MODEL]
        self.name = EMBEDDING_MODEL
        self.dim = 1024
        # Tuned by hand on short spoken notes: related passages score ~0.4-0.65,
        # unrelated ones ~0.1-0.36.
        self.min_score = 0.40
        self.score_window = 0.10
        self.unload_after_s = unload_after_s
        self.batch_size = batch_size
        self._lock = threading.RLock()
        self._model = None
        self._tokenizer = None
        self._device = "cpu"
        self._last_used = 0.0
        threading.Thread(target=self._idle_unloader, name="embed-unload", daemon=True).start()

    def _load(self) -> None:
        if self._model is not None:
            return
        import torch
        from transformers import AutoModel, AutoTokenizer

        t0 = time.monotonic()
        self._device = "cuda" if torch.cuda.is_available() else "cpu"
        dtype = torch.float16 if self._device == "cuda" else torch.float32
        self._tokenizer = load_pretrained(self.ref, AutoTokenizer.from_pretrained, padding_side="left")
        self._model = load_pretrained(self.ref, AutoModel.from_pretrained, dtype=dtype)
        self._model.to(self._device).eval()
        log.info("Loaded %s on %s in %.1fs", self.ref.repo, self._device, time.monotonic() - t0)

    def unload(self) -> None:
        with self._lock:
            if self._model is None:
                return
            self._model = None
            self._tokenizer = None
            try:
                import torch

                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:
                pass
            log.info("Unloaded %s", self.ref.repo)

    def _idle_unloader(self) -> None:
        while True:
            time.sleep(30)
            with self._lock:
                if self._model is not None and time.monotonic() - self._last_used > self.unload_after_s:
                    self.unload()

    def _embed(self, texts: list[str]) -> np.ndarray:
        import torch
        import torch.nn.functional as F

        with self._lock:
            self._load()
            out = []
            for i in range(0, len(texts), self.batch_size):
                batch = self._tokenizer(
                    texts[i : i + self.batch_size], padding=True, truncation=True,
                    max_length=2048, return_tensors="pt",
                ).to(self._device)
                with torch.inference_mode():
                    hidden = self._model(**batch).last_hidden_state
                # Left padding puts every sequence's last token in the final position.
                pooled = F.normalize(hidden[:, -1].float(), p=2, dim=1)
                out.append(pooled.cpu().numpy())
            self._last_used = time.monotonic()
        return np.concatenate(out).astype(np.float32) if out else np.zeros((0, self.dim), np.float32)

    def embed_documents(self, texts: list[str]) -> np.ndarray:
        return self._embed(texts)

    def embed_query(self, text: str) -> np.ndarray:
        return self._embed([f"Instruct: {QUERY_TASK}\nQuery:{text}"])[0]


class FakeEmbedder:
    """Deterministic bag-of-words vectors for tests: shared words mean similar vectors."""

    name = "fake"
    dim = 256
    min_score = 0.1
    score_window = 0.5
    # A few synonyms so tests can check matching on meaning, not just words.
    SYNONYMS = {"dentist": "teeth", "dental": "teeth", "cleaning": "teeth", "workout": "gym", "exercise": "gym"}

    def _vec(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, np.float32)
        for word in re.findall(r"[a-z]+", text.lower()):
            word = self.SYNONYMS.get(word, word)
            if len(word) < 3:
                continue
            h = int(hashlib.md5(word.encode()).hexdigest(), 16)
            v[h % self.dim] += 1.0
        n = np.linalg.norm(v)
        return v / n if n else v

    def embed_documents(self, texts: list[str]) -> np.ndarray:
        return np.stack([self._vec(t) for t in texts]) if texts else np.zeros((0, self.dim), np.float32)

    def embed_query(self, text: str) -> np.ndarray:
        return self._vec(text)

    def unload(self) -> None:
        pass


def make_embedder(name: str, unload_after_minutes: int = 5) -> Embedder:
    if name == "fake":
        return FakeEmbedder()
    return QwenEmbedder(unload_after_s=unload_after_minutes * 60)
