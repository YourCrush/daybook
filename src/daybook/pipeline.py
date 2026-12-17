"""The processing pipeline: one background worker moves entries through stages.

Stages: transcribe -> correct -> understand (and file) -> mirror -> search index.
The next stage is worked out from what the entry already has, so a crash or
restart resumes where it left off, and "Retry" simply re-queues the entry.
"""

from __future__ import annotations

import logging
import queue
import threading
import traceback
from datetime import datetime

from . import todos
from .audio import decode_mono_16k
from .config import LONG_ENTRY_MINUTES, Paths, SettingsStore
from .db import Database, now_iso
from .embeddings import Embedder, make_embedder
from .llm import LLMError, NoApiKey
from .local_llm import Assistant, LocalLLM
from .mirror import Mirror
from .processing import (
    Correction,
    apply_corrections,
    correct_transcript,
    file_entry,
    locate_excerpt,
    topic_index,
    understand,
    vocabulary_terms,
)
from .search import VectorIndex, index_entry
from .transcribe import Transcriber, make_transcriber, segments_from_words

log = logging.getLogger(__name__)

# Entry statuses shown in the UI.
QUEUED, TRANSCRIBING, CORRECTING, UNDERSTANDING = "queued", "transcribing", "correcting", "understanding"
DONE, FAILED, NEEDS_KEY = "done", "failed", "needs_api_key"
ACTIVE = (QUEUED, TRANSCRIBING, CORRECTING, UNDERSTANDING)


class Pipeline:
    def __init__(self, db: Database, paths: Paths, settings: SettingsStore, llm: Assistant, mirror: Mirror,
                 local: LocalLLM | None = None):
        self.db = db
        self.paths = paths
        self.settings = settings
        self.llm = llm
        self.mirror = mirror
        # Items are (job, entry_id); job is "process" or "index".
        self._queue: queue.Queue[tuple[str, str]] = queue.Queue()
        self._queued: set[tuple[str, str]] = set()
        self._lock = threading.Lock()
        self._transcriber: Transcriber | None = None
        # The GPU model runs one clip at a time (entries and spoken answers).
        # A local language model takes turns with it through the same lock.
        self._gpu_lock = threading.Lock()
        self._local = local
        if local:
            local.attach(self._gpu_lock, self._free_gpu)
        self._transcriber_key: tuple | None = None
        self._embedder: Embedder | None = None
        self._embedder_key: tuple | None = None
        self.vectors = VectorIndex(db)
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
        # Finished entries not yet in the search index (e.g. from before search existed).
        for row in self.db.all(
            "SELECT id FROM entries WHERE deleted_at IS NULL AND status = ? AND indexed_at IS NULL"
            " AND transcript IS NOT NULL ORDER BY recorded_at",
            (DONE,),
        ):
            self.reindex(row["id"])
        self._thread.start()

    def enqueue(self, entry_id: str) -> None:
        with self._lock:
            if ("process", entry_id) in self._queued:
                return
            self._queued.add(("process", entry_id))
        if self.current != entry_id:
            self.db.update_entry(entry_id, status=QUEUED, error=None)
        self._queue.put(("process", entry_id))

    def reindex(self, entry_id: str) -> None:
        """Refresh an entry's search passages in the background (after edits)."""
        with self._lock:
            if ("index", entry_id) in self._queued:
                return
            self._queued.add(("index", entry_id))
        self._queue.put(("index", entry_id))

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

    def embedder(self) -> Embedder:
        s = self.settings.get()
        key = (s.embedder, s.unload_after_minutes)
        if self._embedder is None or self._embedder_key != key:
            if self._embedder is not None:
                self._embedder.unload()
            self._embedder = make_embedder(s.embedder, s.unload_after_minutes)
            self._embedder_key = key
        return self._embedder

    def _free_gpu(self) -> None:
        """Unload the speech and search models to make room for the local language model."""
        if self._transcriber is not None:
            self._transcriber.unload()
        if self._embedder is not None:
            self._embedder.unload()

    def _speech_to_text(self, samples):
        with self._gpu_lock:
            if self._local:
                self._local.release()  # does nothing unless a local language model is loaded
            return self.transcriber().transcribe(samples, self.settings.get().language)

    def transcriber_status(self) -> dict:
        if self._transcriber is None:
            return {"engine": self.settings.get().transcriber, "loaded": False, "loading": False}
        return self._transcriber.status()

    # ---- worker --------------------------------------------------------

    def _run(self) -> None:
        while True:
            job, entry_id = self._queue.get()
            with self._lock:
                self._queued.discard((job, entry_id))
            self.current = entry_id if job == "process" else None
            try:
                if job == "process":
                    self.process(entry_id)
                else:
                    self._index(entry_id)
            except Exception:  # never let one entry kill the worker
                log.exception("Unexpected error in %s for %s", job, entry_id)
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
            if entry["title"] is None or entry["refile_requested_at"]:
                stage = UNDERSTANDING
                self._understand(entry)
            self.db.update_entry(entry_id, status=DONE, failed_stage=None, error=None, refile_requested_at=None)
            self.mirror.write_entry(entry_id)
            self._index(entry_id)
        except NoApiKey as e:
            self.db.update_entry(entry_id, status=NEEDS_KEY, failed_stage=stage, error=str(e))
        except LLMError as e:
            self.db.update_entry(entry_id, status=FAILED, failed_stage=stage, error=str(e))
        except Exception as e:
            log.error("Stage %s failed for %s:\n%s", stage, entry_id, traceback.format_exc())
            self.db.update_entry(
                entry_id, status=FAILED, failed_stage=stage, error=f"{type(e).__name__}: {e}"
            )

    def transcribe_clip(self, path) -> str:
        """Transcribe a short recording, such as a spoken answer, and return its text."""
        samples = decode_mono_16k(path)
        return self._speech_to_text(samples).text.strip()

    def _index(self, entry_id: str) -> None:
        """Search indexing never fails an entry: on error it's retried at next start."""
        try:
            n = index_entry(self.db, self.embedder(), self.vectors, entry_id)
            log.info("Indexed %s (%d passages)", entry_id, n)
        except Exception:
            log.exception("Couldn't index %s for search; will retry next start", entry_id)

    def _transcribe(self, entry: dict) -> None:
        self.db.update_entry(entry["id"], status=TRANSCRIBING)
        if not entry["audio_path"]:
            raise RuntimeError("This entry has no audio to transcribe.")
        audio_file = self.paths.audio_file(entry["audio_path"])
        if audio_file is None or not audio_file.exists():
            raise RuntimeError("The audio file for this entry is missing.")
        samples = decode_mono_16k(audio_file)
        result = self._speech_to_text(samples)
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

    def _should_ask(self, entry: dict) -> bool:
        """One round of questions per entry, if the setting allows it."""
        mode = self.settings.get().followups
        if mode == "off":
            return False
        if mode == "long" and (entry["duration_s"] or 0) < LONG_ENTRY_MINUTES * 60:
            return False
        asked = self.db.one("SELECT 1 FROM followups WHERE entry_id = ? LIMIT 1", (entry["id"],))
        return asked is None

    def _understand(self, entry: dict) -> None:
        self.db.update_entry(entry["id"], status=UNDERSTANDING)
        s = self.settings.get()
        entry_id = entry["id"]
        ask = self._should_ask(entry)
        # To-dos from other entries that this one might say are finished.
        open_todos = self.db.all(
            """SELECT t.id, t.text, t.due_date FROM todos t LEFT JOIN entries e ON e.id = t.entry_id
               WHERE t.done_at IS NULL AND t.deleted_at IS NULL AND coalesce(t.entry_id, '') != ?
                 AND (t.entry_id IS NULL OR (e.deleted_at IS NULL AND e.recorded_at <= ?))
               ORDER BY t.created_at DESC LIMIT 80""",
            (entry_id, entry["recorded_at"]),
        )
        answers = self.db.all(
            "SELECT question, answer FROM followups WHERE entry_id = ? AND status = 'answered' ORDER BY idx",
            (entry_id,),
        )
        result = understand(
            self.llm,
            model=s.models.understanding,
            transcript=entry["transcript"],
            recorded_at=datetime.fromisoformat(entry["recorded_at"]),
            topics=topic_index(self.db),
            strictness=s.topic_strictness,
            entry_id=entry_id,
            ask_followups=ask,
            open_todos=open_todos,
            answers=answers,
        )
        segments = self.db.all(
            "SELECT text, start_s, end_s FROM entry_segments WHERE entry_id = ? ORDER BY idx",
            (entry_id,),
        )
        changes = file_entry(self.db, entry_id, result, segments)
        for topic_id in changes["topic_ids"]:
            self.mirror.write_topic(topic_id)
        if ask and result.followups:
            now = now_iso()
            with self.db.write() as conn:
                for i, f in enumerate(result.followups):
                    start, _ = locate_excerpt(f.about, segments)
                    conn.execute(
                        "INSERT INTO followups(entry_id, idx, question, about, start_s, created_at)"
                        " VALUES (?, ?, ?, ?, ?, ?)",
                        (entry_id, i, f.question.strip(), f.about.strip() or None, start, now),
                    )
        for f in result.finished_todos:
            todos.suggest_done(self.db, entry_id, f.todo_id, f.quote)
