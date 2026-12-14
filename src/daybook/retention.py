"""Audio retention: the only thing Daybook ever deletes on its own.

Audio files past their expiry date are removed. The entry, transcript, word
timings and notes are kept.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime

from .config import Paths
from .db import Database, now_iso

log = logging.getLogger(__name__)


def expire_audio(db: Database, paths: Paths, now: datetime | None = None) -> int:
    now = now or datetime.now().astimezone()
    rows = db.all(
        "SELECT id, audio_path, audio_expires_at FROM entries"
        " WHERE audio_path IS NOT NULL AND audio_deleted_at IS NULL AND audio_expires_at IS NOT NULL"
    )
    removed = 0
    for row in rows:
        if datetime.fromisoformat(row["audio_expires_at"]) > now:
            continue
        target = paths.audio_file(row["audio_path"])
        if target is not None:
            target.unlink(missing_ok=True)
        db.update_entry(row["id"], audio_deleted_at=now_iso())
        removed += 1
    if removed:
        log.info("Removed %d expired audio files", removed)
    return removed


def start_daily(db: Database, paths: Paths) -> threading.Thread:
    def loop():
        stop = threading.Event()
        while True:
            try:
                expire_audio(db, paths)
            except Exception:
                log.exception("Audio retention check failed")
            stop.wait(6 * 3600)  # every 6 hours; expiry is by date, so this is plenty

    t = threading.Thread(target=loop, name="retention", daemon=True)
    t.start()
    return t
