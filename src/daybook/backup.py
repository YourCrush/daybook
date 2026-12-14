"""Backups: a zip of the whole journal, written to a folder you choose.

A backup holds a consistent snapshot of the database (SQLite's backup API, so
it's safe while Daybook is running), settings.json, the notes folder and,
optionally, the audio. It never holds the API key, which stays in the system's
credential store.

Restoring never deletes anything. It's staged and finished at the next start,
before the database is opened: the current journal is moved aside into a
"before restore" folder inside the data folder, then the backup is unpacked.

Old backups are only removed when you've chosen to keep a fixed number, and
then only files that Daybook itself named.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import sqlite3
import threading
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

from . import __version__
from .config import Paths
from .db import Database, now_iso

log = logging.getLogger(__name__)

NAME = "Daybook backup {stamp}.zip"
NAME_RE = re.compile(r"^Daybook backup (\d{4}-\d{2}-\d{2} \d{6})\.zip$")
MANIFEST = "daybook-backup.json"
PENDING = "restore-pending.json"
STATE_LAST = "backup.last_at"
STATE_ERROR = "backup.last_error"
EVERY = {"daily": timedelta(days=1), "weekly": timedelta(days=7)}
# Audio is already compressed; storing it as-is is much faster than deflating it again.
STORED_SUFFIXES = {".ogg", ".opus", ".m4a", ".mp3", ".wav", ".flac", ".webm", ".aac"}


class BackupError(Exception):
    """Something to tell the user, like a folder that can't be written to."""


def _schema_version(db_path: Path) -> int:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def _state(db: Database, key: str) -> str | None:
    row = db.one("SELECT value FROM app_state WHERE key = ?", (key,))
    return json.loads(row["value"]) if row and row["value"] else None


def _set_state(db: Database, key: str, value) -> None:
    with db.write() as conn:
        conn.execute(
            "INSERT INTO app_state(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value)),
        )


def list_backups(folder: Path) -> list[dict]:
    """Daybook's own backups in a folder, newest first."""
    if not folder.is_dir():
        return []
    out = []
    for f in folder.iterdir():
        m = NAME_RE.match(f.name)
        if m and f.is_file():
            when = datetime.strptime(m.group(1), "%Y-%m-%d %H%M%S")
            out.append({"name": f.name, "created": when.isoformat(timespec="seconds"), "bytes": f.stat().st_size})
    return sorted(out, key=lambda b: b["created"], reverse=True)


def create(db: Database, paths: Paths, folder: Path, include_audio: bool = True, keep: int = 0) -> dict:
    """Write one backup now. Returns its listing entry."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise BackupError(f"Couldn't use the backup folder: {e.strerror or e}") from e
    stamp = datetime.now().strftime("%Y-%m-%d %H%M%S")
    final = folder / NAME.format(stamp=stamp)
    partial = folder / (final.name + ".partial")
    snapshot = paths.tmp / f"backup-{stamp}.db"
    paths.tmp.mkdir(parents=True, exist_ok=True)
    try:
        src = sqlite3.connect(db.path)
        dst = sqlite3.connect(snapshot)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        counts = {
            "entries": db.one("SELECT count(*) AS n FROM entries WHERE deleted_at IS NULL")["n"],
            "topics": db.one("SELECT count(*) AS n FROM topics WHERE deleted_at IS NULL")["n"],
        }
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            z.writestr(MANIFEST, json.dumps({
                "app_version": __version__,
                "schema_version": _schema_version(snapshot),
                "created_at": now_iso(),
                "includes_audio": include_audio,
                **counts,
            }, indent=2))
            z.write(snapshot, "daybook.db")
            if paths.settings.exists():
                z.write(paths.settings, "settings.json")
            folders = [paths.notes] + ([paths.audio] if include_audio else [])
            for base in folders:
                for f in sorted(base.rglob("*")):
                    if f.is_file():
                        kind = zipfile.ZIP_STORED if f.suffix.lower() in STORED_SUFFIXES else zipfile.ZIP_DEFLATED
                        z.write(f, f.relative_to(paths.root).as_posix(), compress_type=kind)
        partial.replace(final)
    except OSError as e:
        partial.unlink(missing_ok=True)
        raise BackupError(f"Couldn't write the backup: {e.strerror or e}") from e
    finally:
        snapshot.unlink(missing_ok=True)
    if keep > 0:
        for old in list_backups(folder)[keep:]:
            (folder / old["name"]).unlink(missing_ok=True)
            log.info("Removed old backup %s (keeping the newest %d)", old["name"], keep)
    _set_state(db, STATE_LAST, now_iso())
    _set_state(db, STATE_ERROR, None)
    log.info("Wrote backup %s", final)
    return next(b for b in list_backups(folder) if b["name"] == final.name)


def inspect(path: Path) -> dict:
    """Read a backup's manifest, checking it's a Daybook backup this version can restore."""
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            if MANIFEST not in names or "daybook.db" not in names:
                raise BackupError("That file isn't a Daybook backup.")
            manifest = json.loads(z.read(MANIFEST))
    except (OSError, zipfile.BadZipFile) as e:
        raise BackupError("That backup can't be opened. It may be incomplete or damaged.") from e
    from .db import MIGRATIONS

    if manifest.get("schema_version", 0) > len(MIGRATIONS):
        raise BackupError("That backup was made by a newer version of Daybook. Update Daybook first.")
    return manifest


def stage_restore(paths: Paths, backup: Path) -> dict:
    """Check a backup and mark it to be restored at the next start."""
    manifest = inspect(backup)
    (paths.root / PENDING).write_text(
        json.dumps({"backup": str(backup), "staged_at": now_iso()}), encoding="utf-8"
    )
    return manifest


def cancel_restore(paths: Paths) -> None:
    (paths.root / PENDING).unlink(missing_ok=True)


def pending_restore(paths: Paths) -> dict | None:
    f = paths.root / PENDING
    if not f.exists():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except ValueError:
        return None


def apply_pending_restore(paths: Paths) -> Path | None:
    """Run at startup, before the database is opened. Returns the folder the
    previous journal was moved to, or None if there was nothing to restore."""
    pending = pending_restore(paths)
    if pending is None:
        return None
    (paths.root / PENDING).unlink(missing_ok=True)
    backup = Path(pending["backup"])
    try:
        inspect(backup)
    except BackupError:
        log.exception("Restore skipped: %s", backup)
        return None
    aside = paths.root / f"before restore {datetime.now():%Y-%m-%d %H%M%S}"
    aside.mkdir()
    for name in ("daybook.db", "daybook.db-wal", "daybook.db-shm", "settings.json", "notes", "audio"):
        src = paths.root / name
        if src.exists():
            shutil.move(str(src), str(aside / name))
    with zipfile.ZipFile(backup) as z:
        for member in z.namelist():
            if member == MANIFEST:
                continue
            target = (paths.root / member).resolve()
            if paths.root.resolve() not in target.parents:
                continue  # never write outside the data folder
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(member) as src_f, open(target, "wb") as out:
                shutil.copyfileobj(src_f, out)
    for d in (paths.notes, paths.audio):
        d.mkdir(exist_ok=True)
    log.info("Restored %s; the previous journal is in %s", backup, aside)
    return aside


def status(db: Database, settings) -> dict:
    s = settings.get().backup
    folder = Path(s.folder) if s.folder else None
    return {
        "settings": s.model_dump(),
        "last_at": _state(db, STATE_LAST),
        "last_error": _state(db, STATE_ERROR),
        "backups": list_backups(folder) if folder else [],
    }


def due(db: Database, settings, now: datetime | None = None) -> bool:
    s = settings.get().backup
    if s.every == "off" or not s.folder:
        return False
    last = _state(db, STATE_LAST)
    if not last:
        return True
    now = now or datetime.now().astimezone()
    return now - datetime.fromisoformat(last) >= EVERY[s.every]


def start_schedule(db: Database, paths: Paths, settings) -> threading.Thread:
    """Check every 30 minutes whether a scheduled backup is due."""
    failed_at = 0.0

    def loop() -> None:
        nonlocal failed_at
        time.sleep(60)  # let startup finish first
        while True:
            try:
                if due(db, settings) and time.monotonic() - failed_at > 6 * 3600:
                    s = settings.get().backup
                    create(db, paths, Path(s.folder), s.include_audio, s.keep)
            except Exception as e:
                failed_at = time.monotonic()
                _set_state(db, STATE_ERROR, str(e))
                log.exception("Scheduled backup failed")
            time.sleep(30 * 60)

    t = threading.Thread(target=loop, name="backup", daemon=True)
    t.start()
    return t
