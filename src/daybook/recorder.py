"""Microphone recording in the backend with sounddevice (PortAudio).

Audio is streamed to a WAV file as it arrives, so a crash mid-recording still
leaves the audio on disk. On stop, the caller turns it into an entry.
"""

from __future__ import annotations

import threading
import time
import wave
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np


@dataclass
class FinishedRecording:
    wav_path: Path
    started_at: datetime
    duration_s: float
    sample_rate: int


def list_input_devices() -> list[dict]:
    import sounddevice as sd

    devices = []
    try:
        hostapis = sd.query_hostapis()
        # Each host API has its own default input; mark that one per API.
        defaults = {api.get("default_input_device") for api in hostapis}
        for idx, dev in enumerate(sd.query_devices()):
            if dev["max_input_channels"] < 1:
                continue
            api = hostapis[dev["hostapi"]]["name"]
            # WASAPI and MME list the same mics again; keep the clearest set.
            if api not in ("Windows WASAPI", "MME") and len(hostapis) > 1:
                continue
            devices.append(
                {
                    "index": idx,
                    "name": dev["name"],
                    "hostapi": api,
                    "default": idx in defaults,
                }
            )
    except Exception:  # PortAudio errors surface as several types
        return []
    # Prefer WASAPI entries when both exist.
    wasapi = [d for d in devices if d["hostapi"] == "Windows WASAPI"]
    return wasapi or devices


class Recorder:
    def __init__(self, tmp_dir: Path):
        self.tmp_dir = tmp_dir
        self._lock = threading.Lock()
        self._stream = None
        self._wav: wave.Wave_write | None = None
        self._path: Path | None = None
        self._started_at: datetime | None = None
        self._t0 = 0.0
        self._frames = 0
        self._rate = 0
        self._level = 0.0
        self.last_error: str | None = None

    @property
    def is_recording(self) -> bool:
        return self._stream is not None

    def status(self) -> dict:
        return {
            "recording": self.is_recording,
            "elapsed_s": round(time.monotonic() - self._t0, 1) if self.is_recording else 0,
            "level": round(self._level, 3),
            "error": self.last_error,
        }

    def start(self, device: str | None) -> None:
        import sounddevice as sd

        with self._lock:
            if self._stream is not None:
                return
            self.last_error = None
            dev = _resolve_device(device)
            info = sd.query_devices(dev, "input")
            rate = int(info["default_samplerate"])
            started = datetime.now().astimezone()
            path = self.tmp_dir / f"recording-{started:%Y%m%d-%H%M%S}.wav"
            wav = wave.open(str(path), "wb")
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(rate)

            def callback(indata, frames, _time, status):  # runs on PortAudio's thread
                mono = indata[:, 0] if indata.ndim > 1 else indata
                peak = float(np.abs(mono).max()) if mono.size else 0.0
                self._level = max(peak, self._level * 0.85)
                pcm = np.clip(mono * 32767, -32768, 32767).astype("<i2")
                wav.writeframes(pcm.tobytes())
                self._frames += frames

            stream = sd.InputStream(
                device=dev, channels=1, samplerate=rate, dtype="float32", callback=callback
            )
            stream.start()
            self._stream, self._wav, self._path = stream, wav, path
            self._started_at, self._t0, self._frames, self._rate = (
                started,
                time.monotonic(),
                0,
                rate,
            )

    def stop(self) -> FinishedRecording | None:
        with self._lock:
            if self._stream is None:
                return None
            stream, wav, path = self._stream, self._wav, self._path
            self._stream = None
            try:
                stream.stop()
                stream.close()
            finally:
                wav.close()
            self._level = 0.0
            return FinishedRecording(
                wav_path=path,
                started_at=self._started_at,
                duration_s=self._frames / self._rate if self._rate else 0.0,
                sample_rate=self._rate,
            )

    def cancel(self) -> None:
        rec = self.stop()
        if rec:
            rec.wav_path.unlink(missing_ok=True)


def _resolve_device(device: str | None):
    if device is None or device == "":
        return None
    # Settings store the device name, because indexes change when devices are
    # plugged in or out. Map the name back to the current index.
    for d in list_input_devices():
        if d["name"] == device:
            return d["index"]
    return None  # the saved mic is gone; fall back to the system default
