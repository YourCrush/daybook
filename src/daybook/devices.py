"""Where the local models run: an NVIDIA GPU (CUDA), Apple Silicon's GPU (MPS),
or the CPU. Set DAYBOOK_DEVICE=cpu to force the CPU, for example to rule out a
GPU problem.
"""

from __future__ import annotations

import logging
import os

log = logging.getLogger(__name__)

# Let operations that Apple's GPU backend doesn't support yet run on the CPU
# instead of failing. Must be set before torch is imported.
os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")


def _mps_bf16_works(torch) -> bool:
    try:
        x = torch.ones(4, dtype=torch.bfloat16, device="mps")
        return bool((x * 2).sum().item() == 8)
    except Exception:
        return False


def pick(job: str):
    """(device, dtype) for a job: "speech" or "embedding"."""
    import torch

    forced = os.environ.get("DAYBOOK_DEVICE", "").strip().lower()
    if forced == "cpu":
        return "cpu", torch.float32
    if torch.cuda.is_available() and forced in ("", "cuda"):
        return "cuda", torch.bfloat16 if job == "speech" else torch.float16
    if torch.backends.mps.is_available() and forced in ("", "mps"):
        if job == "embedding":
            return "mps", torch.float16
        return "mps", torch.bfloat16 if _mps_bf16_works(torch) else torch.float32
    return "cpu", torch.float32


def free_memory(device: str | None) -> None:
    try:
        import torch

        if device == "cuda" and torch.cuda.is_available():
            torch.cuda.empty_cache()
        elif device == "mps" and torch.backends.mps.is_available():
            torch.mps.empty_cache()
    except Exception:
        log.debug("Couldn't free GPU memory", exc_info=True)
