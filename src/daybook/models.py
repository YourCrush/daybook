"""Hugging Face models Daybook runs locally, pinned to exact versions.

Pinning means a new upload on the Hub never triggers a surprise multi-GB
download: the app loads the pinned files from the local cache, and only goes
online when they're missing (first run, or after a deliberate version bump).
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

# Quiet the Hub and transformers before they're imported anywhere.
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")

log = logging.getLogger(__name__)
T = TypeVar("T")


@dataclass(frozen=True)
class ModelRef:
    repo: str
    revision: str
    label: str
    size_gb: float


MODELS: dict[str, ModelRef] = {
    "cohere-transcribe-2": ModelRef(
        "CohereLabs/cohere-transcribe-2.0", "9a3e4a35285e4d7a390bd632bc6a90c871fc7531",
        "Cohere Transcribe 2", 4.3,
    ),
    "cohere-transcribe-2-nano": ModelRef(
        "CohereLabs/cohere-transcribe-2.0-nano", "6ae4cfe3a74eb329fc34d991e52fc027d0210ff7",
        "Cohere Transcribe 2 Nano", 0.9,
    ),
    "qwen3-embedding-0.6b": ModelRef(
        "Qwen/Qwen3-Embedding-0.6B", "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3",
        "Qwen3 Embedding 0.6B", 1.2,
    ),
}
EMBEDDING_MODEL = "qwen3-embedding-0.6b"


def load_pretrained[T](ref: ModelRef, loader: Callable[..., T], **kwargs) -> T:
    """Call ``loader(repo, revision=..., **kwargs)``, preferring the local cache."""
    try:
        return loader(ref.repo, revision=ref.revision, local_files_only=True, **kwargs)
    except OSError:
        log.info("Downloading %s (%.1f GB, only needed once)", ref.label, ref.size_gb)
        return loader(ref.repo, revision=ref.revision, **kwargs)


def download(key: str) -> str:
    from huggingface_hub import snapshot_download

    ref = MODELS[key]
    print(f"Downloading {ref.label} ({ref.size_gb:.1f} GB, only needed once)...")
    return snapshot_download(ref.repo, revision=ref.revision)
