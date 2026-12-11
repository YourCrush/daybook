"""Turning a recording or an uploaded file into a new entry."""

from __future__ import annotations

import shutil
from datetime import datetime, timedelta
from pathlib import Path

from .audio import (
    ACCEPTED_SUFFIXES,
    SAMPLE_RATE,
    creation_time,
    decode_mono_16k,
    encode_opus,
    waveform_peaks,
)
from .config import Paths
from .db import Database, new_entry_id, now_iso, to_json

MIN_SECONDS = 1.0


class IngestError(ValueError):
    pass


def _audio_dest(paths: Paths, entry_id: str, when: datetime, suffix: str) -> Path:
    folder = paths.audio / f"{when:%Y}" / f"{when:%m}"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{entry_id}{suffix}"


def _insert_entry(
    db: Database, paths: Paths, *, entry_id: str, recorded_at: datetime, source: str,
    original_filename: str | None, audio_file: Path, duration_s: float, peaks: list[float],
    retention_days: int,
) -> str:
    created = now_iso()
    expires = (datetime.now().astimezone() + timedelta(days=retention_days)).isoformat(timespec="seconds")
    with db.write() as conn:
        conn.execute(
            """INSERT INTO entries(id, created_at, recorded_at, local_date, source, original_filename,
                   audio_path, audio_expires_at, duration_s, waveform, status, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                entry_id,
                created,
                recorded_at.isoformat(timespec="seconds"),
                f"{recorded_at:%Y-%m-%d}",
                source,
                original_filename,
                audio_file.relative_to(paths.root).as_posix(),
                expires,
                round(duration_s, 2),
                to_json(peaks),
                "queued",
                created,
            ),
        )
    return entry_id


def from_recording(db: Database, paths: Paths, wav: Path, started_at: datetime, retention_days: int) -> str:
    samples = decode_mono_16k(wav)
    duration = samples.size / SAMPLE_RATE
    if duration < MIN_SECONDS:
        wav.unlink(missing_ok=True)
        raise IngestError("That recording was too short to keep.")
    entry_id = new_entry_id(started_at)
    dest = _audio_dest(paths, entry_id, started_at, ".ogg")
    try:
        dest = encode_opus(samples, SAMPLE_RATE, dest)
    except Exception:
        # Compression is an optimization; keep the WAV if it fails.
        dest = dest.with_suffix(".wav")
        shutil.copy2(wav, dest)
    _insert_entry(
        db, paths, entry_id=entry_id, recorded_at=started_at, source="mic",
        original_filename=None, audio_file=dest, duration_s=duration,
        peaks=waveform_peaks(samples), retention_days=retention_days,
    )
    wav.unlink(missing_ok=True)
    return entry_id


def from_upload(
    db: Database, paths: Paths, tmp_file: Path, original_name: str,
    last_modified: datetime | None, retention_days: int,
) -> str:
    suffix = Path(original_name).suffix.lower()
    if suffix not in ACCEPTED_SUFFIXES:
        raise IngestError(f"Daybook can't read {suffix or 'that kind of'} files. Use .m4a, .mp3 or .wav.")
    try:
        samples = decode_mono_16k(tmp_file)
    except Exception as e:
        raise IngestError(f"Couldn't read the audio in {original_name}.") from e
    duration = samples.size / SAMPLE_RATE
    if duration < MIN_SECONDS:
        raise IngestError(f"{original_name} has less than a second of audio.")
    recorded_at = creation_time(tmp_file) or last_modified or datetime.now().astimezone()
    entry_id = new_entry_id(recorded_at)
    dest = _audio_dest(paths, entry_id, recorded_at, suffix)
    shutil.move(tmp_file, dest)
    return _insert_entry(
        db, paths, entry_id=entry_id, recorded_at=recorded_at, source="upload",
        original_filename=original_name, audio_file=dest, duration_s=duration,
        peaks=waveform_peaks(samples), retention_days=retention_days,
    )
