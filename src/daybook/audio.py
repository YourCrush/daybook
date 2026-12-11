"""Audio decoding and encoding with PyAV (FFmpeg libraries bundled in the wheel)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import av
import numpy as np

SAMPLE_RATE = 16_000
ACCEPTED_SUFFIXES = {".m4a", ".mp3", ".wav", ".aac", ".mp4", ".ogg", ".opus", ".flac", ".webm"}


def decode_mono_16k(path: Path) -> np.ndarray:
    """Decode any audio file to a float32 mono array at 16 kHz."""
    chunks: list[np.ndarray] = []
    with av.open(str(path)) as container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise ValueError(f"{path.name} has no audio track")
        resampler = av.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
        for frame in container.decode(stream):
            for out in resampler.resample(frame):
                chunks.append(out.to_ndarray().reshape(-1))
        for out in resampler.resample(None):
            chunks.append(out.to_ndarray().reshape(-1))
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(chunks).astype(np.float32, copy=False)


def waveform_peaks(samples: np.ndarray, buckets: int = 96) -> list[float]:
    """Peak level per bucket, scaled 0..1, for drawing a waveform."""
    if samples.size == 0:
        return [0.0] * buckets
    edges = np.linspace(0, samples.size, buckets + 1, dtype=int)
    peaks = np.array(
        [np.abs(samples[a:b]).max() if b > a else 0.0 for a, b in zip(edges[:-1], edges[1:], strict=True)]
    )
    top = float(np.percentile(peaks, 98)) or float(peaks.max()) or 1.0
    return [round(float(min(p / top, 1.0)), 3) for p in peaks]


def creation_time(path: Path) -> datetime | None:
    """The recording time stored in the file (iPhone voice memos have it)."""
    try:
        with av.open(str(path)) as container:
            raw = container.metadata.get("creation_time") or container.metadata.get("date")
    except av.FFmpegError:
        return None
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return None


def encode_opus(samples: np.ndarray, sample_rate: int, dest: Path, bitrate: int = 32_000) -> Path:
    """Write mono float32 samples to an Ogg/Opus file (small, good for speech)."""
    dest = dest.with_suffix(".ogg")
    with av.open(str(dest), mode="w", format="ogg") as container:
        stream = container.add_stream("libopus", rate=48_000)
        stream.bit_rate = bitrate
        stream.layout = "mono"
        resampler = av.AudioResampler(format="flt", layout="mono", rate=48_000)
        block = 4_800
        for start in range(0, samples.size, block):
            piece = np.ascontiguousarray(samples[start : start + block], dtype=np.float32)
            frame = av.AudioFrame.from_ndarray(piece.reshape(1, -1), format="flt", layout="mono")
            frame.sample_rate = sample_rate
            for out in resampler.resample(frame):
                for packet in stream.encode(out):
                    container.mux(packet)
        for out in resampler.resample(None):
            for packet in stream.encode(out):
                container.mux(packet)
        for packet in stream.encode(None):
            container.mux(packet)
    return dest
