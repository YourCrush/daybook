"""The processing pipeline: one background worker moves entries through stages.

Stages: transcribe -> correct -> understand (and file) -> mirror.
The next stage is worked out from what the entry already has, so a crash or
restart resumes where it left off, and "Retry" simply re-queues the entry.
"""

from __future__ import annotations

import logging
import queue
import threading
import traceback
from datetime import datetime

from .audio import decode_mono_16k
from .config import Paths, SettingsStore
from .db import Database
from .llm import LLM, LLMError, NoApiKey
from .mirror import Mirror
from .processing import (
    Correction,
    apply_corrections,
    correct_transcript,
    file_entry,
    topic_index,
    understand,
    vocabulary_terms,
)
from .transcribe import Transcriber, make_transcriber, segments_from_words

log = logging.getLogger(__name__)

# Entry statuses shown in the UI.
QUEUED, TRANSCRIBING, CORRECTING, UNDERSTANDING = "queued", "transcribing", "correcting", "understanding"
DONE, FAILED, NEEDS_KEY = "done", "failed", "needs_api_key"
ACTIVE = (QUEUED, TRANSCRIBING, CORRECTING, UNDERSTANDING)


class Pipeline:
    def __init__(self, db: Database, paths: Paths, settings: SettingsStore, llm: LLM, mirror: Mirror):
        self.db = db
        self.paths = paths
        self.settings = settings
        self.llm = llm
        self.mirror = mirror
        self._queue: queue.Queue[str] = queue.Queue()
        self._queued: set[str] = set()
        self._lock = threading.Lock()
        self._transcriber: Transcriber | None = None
        self._transcriber_key: tuple | None = None
        self.current: str | None = None
        self._thread = threading.Thread(target=self._run, name="pipeline", daemon=True)

    # ---- control -------------------------------------------------------

    def start(self) -> None:
        # Resume anything that was mid-way when the app last closed.
        for row in self.db.all(
            f"SELECT id FROM entries WHERE deleted_at IS NULL AND status IN ({','.join('?' * len(ACTIVE))})"
            " ORDER BY recorded_at",
            ACTIVE,
        ):
            self.enqueue(row["id"])
        self._thread.start()

    def enqueue(self, entry_id: str) -> None:
        with self._lock:
            if entry_id in self._queued:
                return
            self._queued.add(entry_id)
        if self.current != entry_id:
            self.db.update_entry(entry_id, status=QUEUED, error=None)
        self._queue.put(entry_id)

    def retry_waiting_for_key(self) -> int:
        rows = self.db.all(
            "SELECT id FROM entries WHERE status = ? AND deleted_at IS NULL ORDER BY recorded_at",
            (NEEDS_KEY,),
        )
        for row in rows:
            self.enqueue(row["id"])
        return len(rows)

    def transcriber(self) -> Transcriber:
        s = self.settings.get()
        key = (s.transcriber, s.unload_after_minutes)
        if self._transcriber is None or self._transcriber_key != key:
            if self._transcriber is not None:
                self._transcriber.unload()
            self._transcriber = make_transcriber(s.transcriber, s.unload_after_minutes)
            self._transcriber_key = key
        return self._transcriber

    def transcriber_status(self) -> dict:
        if self._transcriber is None:
            return {"engine": self.settings.get().transcriber, "loaded": False, "loading": False}
        return self._transcriber.status()

    # ---- worker --------------------------------------------------------

    def _run(self) -> None:
        while True:
            entry_id = self._queue.get()
            with self._lock:
                self._queued.discard(entry_id)
            self.current = entry_id
            try:
                self.process(entry_id)
            except Exception:  # never let one entry kill the worker
                log.exception("Unexpected error processing %s", entry_id)
            finally:
                self.current = None

    def process(self, entry_id: str) -> None:
        entry = self.db.one("SELECT * FROM entries WHERE id = ?", (entry_id,))
        if entry is None or entry["deleted_at"]:
            return
        stage = None
        try:
            if entry["transcript_raw"] is None:
                stage = TRANSCRIBING
                self._transcribe(entry)
                entry = self.db.one("SELECT * FROM entries WHERE id = ?", (entry_id,))
            if entry["transcript"] is None:
                stage = CORRECTING
                self._correct(entry)
                entry = self.db.one("SELECT * FROM entries WHERE id = ?", (entry_id,))
            if entry["title"] is None:
                stage = UNDERSTANDING
                self._understand(entry)
            self.db.update_entry(entry_id, status=DONE, failed_stage=None, error=None)
            self.mirror.write_entry(entry_id)
        except NoApiKey as e:
            self.db.update_entry(entry_id, status=NEEDS_KEY, failed_stage=stage, error=str(e))
        except LLMError as e:
            self.db.update_entry(entry_id, status=FAILED, failed_stage=stage, error=str(e))
        except Exception as e:
            log.error("Stage %s failed for %s:\n%s", stage, entry_id, traceback.format_exc())
            self.db.update_entry(
                entry_id, status=FAILED, failed_stage=stage, error=f"{type(e).__name__}: {e}"
            )

    def _transcribe(self, entry: dict) -> None:
        self.db.update_entry(entry["id"], status=TRANSCRIBING)
        if not entry["audio_path"]:
            raise RuntimeError("This entry has no audio to transcribe.")
        audio_file = self.paths.root / entry["audio_path"]
        if not audio_file.exists():
            raise RuntimeError("The audio file for this entry is missing.")
        samples = decode_mono_16k(audio_file)
        result = self.transcriber().transcribe(samples, self.settings.get().language)
        segments = segments_from_words(result.words, result.text)
        with self.db.write() as conn:
            conn.execute("DELETE FROM entry_segments WHERE entry_id = ?", (entry["id"],))
            for i, seg in enumerate(segments):
                conn.execute(
                    "INSERT INTO entry_segments(entry_id, idx, text, start_s, end_s) VALUES (?,?,?,?,?)",
                    (entry["id"], i, seg["text"], seg["start_s"], seg["end_s"]),
                )
        self.db.update_entry(
            entry["id"],
            transcript_raw=result.text,
            words=[w.__dict__ for w in result.words],
            language=result.language,
        )

    def _correct(self, entry: dict) -> None:
        self.db.update_entry(entry["id"], status=CORRECTING)
        vocab = vocabulary_terms(self.db)
        corrections: list[Correction] = []
        if vocab:
            corrections = correct_transcript(
                self.llm,
                model=self.settings.get().models.correction,
                transcript=entry["transcript_raw"],
                vocab=vocab,
                entry_id=entry["id"],
            )
        text, applied = apply_corrections(entry["transcript_raw"], corrections)
        if applied:
            segs = self.db.all(
                "SELECT idx, text FROM entry_segments WHERE entry_id = ? ORDER BY idx", (entry["id"],)
            )
            with self.db.write() as conn:
                for seg in segs:
                    new_text, _ = apply_corrections(seg["text"], corrections)
                    if new_text != seg["text"]:
                        conn.execute(
                            "UPDATE entry_segments SET text = ? WHERE entry_id = ? AND idx = ?",
                            (new_text, entry["id"], seg["idx"]),
                        )
        self.db.update_entry(entry["id"], transcript=text, corrections=applied)

    def _understand(self, entry: dict) -> None:
        self.db.update_entry(entry["id"], status=UNDERSTANDING)
        s = self.settings.get()
        result = understand(
            self.llm,
            model=s.models.understanding,
            transcript=entry["transcript"],
            recorded_at=datetime.fromisoformat(entry["recorded_at"]),
            topics=topic_index(self.db),
            strictness=s.topic_strictness,
            entry_id=entry["id"],
        )
        segments = self.db.all(
            "SELECT text, start_s, end_s FROM entry_segments WHERE entry_id = ? ORDER BY idx",
            (entry["id"],),
        )
        changes = file_entry(self.db, entry["id"], result, segments)
        for topic_id in changes["topic_ids"]:
            self.mirror.write_topic(topic_id)
