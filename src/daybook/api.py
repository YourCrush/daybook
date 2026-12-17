"""The local HTTP API the Daybook window talks to.

Bound to 127.0.0.1 only. Every request must carry the per-launch token (header
``X-Daybook-Token``, or ``?token=`` for media URLs) and a localhost Host header,
so web pages open in a browser can't reach it.
"""

from __future__ import annotations

import json
import logging
import re
import secrets as pysecrets
import shutil
import sys
import tempfile
import threading
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__, credentials
from . import backup as backup_mod
from . import followups as followups_mod
from . import learn as learn_mod
from . import mood as mood_mod
from . import rollups as rollups_mod
from . import tidy as tidy_mod
from . import todos as todos_mod
from . import topics as topics_mod
from . import trash as trash_mod
from .chat import ChatBusy, ChatService
from .config import Paths, SettingsStore
from .db import Database, now_iso, to_json
from .ingest import IngestError, from_recording, from_upload
from .llm import LLMError, NoApiKey
from .local_llm import LocalLLM
from .local_store import LOCAL_MODELS, LocalAIError
from .mirror import Mirror
from .pipeline import ACTIVE, Pipeline
from .recorder import Recorder, list_input_devices
from .rollups import RollupError, RollupService
from .search import Filters, search

log = logging.getLogger(__name__)

WEB_DIR = Path(__file__).parent / "web"
AUDIO_ROUTE = re.compile(r"^/api/entries/[^/]+/audio$")

# The window may only load Daybook's own files and talk to Daybook's own API.
# Nothing in a transcript or a Claude answer can make it fetch from elsewhere
# (for example an image whose address carries journal text).
CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    "media-src 'self' blob:",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
])


@dataclass
class AppState:
    paths: Paths
    db: Database
    settings: SettingsStore
    pipeline: Pipeline
    recorder: Recorder
    mirror: Mirror
    chat: ChatService
    token: str
    port: int = 0
    rollups: RollupService | None = None
    local: LocalLLM | None = None
    # The app window, tray and hotkey (app.py sets it; None in tests and --browser).
    desktop: Any = None


class RecordingProblem(Exception):
    """Starting or stopping a recording failed; the message is for the user."""

    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


def start_recording(state: AppState) -> dict:
    try:
        state.recorder.start(state.settings.get().microphone)
    except Exception as e:
        state.recorder.last_error = f"Couldn't open the microphone: {e}"
        raise RecordingProblem(state.recorder.last_error) from e
    if state.desktop:
        state.desktop.recording_changed(True)
    return state.recorder.status()


def stop_recording(state: AppState) -> str:
    """Stop, save as an entry and queue it. Returns the entry id."""
    rec = state.recorder.stop()
    if rec is None:
        raise RecordingProblem("Nothing is being recorded.")
    if state.desktop:
        state.desktop.recording_changed(False)
    try:
        entry_id = from_recording(
            state.db, state.paths, rec.wav_path, rec.started_at, state.settings.get().audio_retention_days
        )
    except IngestError as e:
        raise RecordingProblem(str(e), 422) from e
    state.pipeline.enqueue(entry_id)
    return entry_id


# ---- request bodies -------------------------------------------------------


class ApiKeyIn(BaseModel):
    key: str


class LocalModelIn(BaseModel):
    model: str


class SegmentEdit(BaseModel):
    idx: int
    text: str


class EntryPatch(BaseModel):
    title: str | None = None
    summary: str | None = None
    segments: list[SegmentEdit] | None = None


class TodoPatch(BaseModel):
    done: bool | None = None
    text: str | None = None
    notes: str | None = None
    due_date: str | None = None
    topic_id: int | None = None


class TodoIn(BaseModel):
    text: str
    notes: str | None = None
    due_date: str | None = None
    topic_id: int | None = None


class SuggestionAnswer(BaseModel):
    accept: bool


class RollupIn(BaseModel):
    start: date
    end: date
    # Quick periods file a finished week or month as weekly or monthly.
    kind: Literal["weekly", "monthly", "custom"] = "custom"


class TidyApply(BaseModel):
    indexes: list[int]


class TrashItem(BaseModel):
    kind: Literal["entry", "chat", "todo", "rollup"]
    id: str | int


class TrashDelete(BaseModel):
    items: list[TrashItem] = []
    confirm: bool = False


class LearnIn(BaseModel):
    heard: str
    corrected: str


class FollowupAnswer(BaseModel):
    answer: str | None = None
    skip: bool = False


class TopicPatch(BaseModel):
    name: str | None = None
    parent_id: int | None = None
    description: str | None = None
    kind: str | None = None


class AskIn(BaseModel):
    question: str
    chat_id: int | None = None


class ChatPatch(BaseModel):
    title: str | None = None
    pinned: bool | None = None


class RestoreIn(BaseModel):
    name: str
    confirm: bool = False


class VocabIn(BaseModel):
    term: str
    sounds_like: list[str] = []
    note: str | None = None


# ---- helpers --------------------------------------------------------------


def _entry_summary(db: Database, e: dict) -> dict:
    topics = db.all(
        "SELECT t.id, t.name, t.kind FROM entry_topics et JOIN topics t ON t.id = et.topic_id"
        " WHERE et.entry_id = ? AND t.deleted_at IS NULL ORDER BY t.kind = 'person', t.name",
        (e["id"],),
    )
    return {
        "id": e["id"],
        "recorded_at": e["recorded_at"],
        "source": e["source"],
        "original_filename": e["original_filename"],
        "duration_s": e["duration_s"],
        "waveform": e["waveform"],
        "status": e["status"],
        "failed_stage": e["failed_stage"],
        "error": e["error"],
        "title": e["title"],
        "summary": e["summary"],
        "mood_valence": e["mood_valence"],
        "mood_label": e["mood_label"],
        "topics": topics,
    }


def create_app(state: AppState) -> FastAPI:
    app = FastAPI(title="Daybook", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    db, paths, pipeline, recorder = state.db, state.paths, state.pipeline, state.recorder

    @app.middleware("http")
    async def guard(request: Request, call_next):
        host = (request.headers.get("host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            return JSONResponse({"detail": "Forbidden host"}, status_code=403)
        # Browsers say where a request came from. Only Daybook's own page may call
        # the API: a web page elsewhere (even one that knew the token) can't.
        if request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
            return JSONResponse({"detail": "Cross-site request"}, status_code=403)
        if request.url.path.startswith("/api/"):
            token = request.headers.get("x-daybook-token")
            # Media elements can't send headers, so audio may carry the token in
            # the URL. Nothing else may: a URL token is easier to leak or forge.
            if token is None and request.method == "GET" and AUDIO_ROUTE.match(request.url.path):
                token = request.query_params.get("token")
            if not token or not pysecrets.compare_digest(token, state.token):
                return JSONResponse({"detail": "Missing or wrong token"}, status_code=401)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    # ---- status & settings ------------------------------------------------

    @app.get("/api/status")
    def status() -> dict:
        active = db.one(
            f"SELECT count(*) AS n FROM entries WHERE deleted_at IS NULL AND status IN ({','.join('?' * len(ACTIVE))})",
            ACTIVE,
        )["n"]
        waiting = db.one(
            "SELECT count(*) AS n FROM entries WHERE deleted_at IS NULL AND status = 'needs_api_key'"
        )["n"]
        ai = state.settings.get().ai
        key = credentials.get_api_key()
        return {
            "version": __version__,
            "ai": ai,
            # Whether the chosen option can work: a key for Claude, or a downloaded model.
            "ai_ready": state.local.ready() if ai == "local" else bool(key),
            "local_ai": state.local.status() if ai == "local" else None,
            "api_key": credentials.describe_key(key),
            "transcriber": pipeline.transcriber_status(),
            "recorder": recorder.status(),
            "processing": active,
            "waiting_for_key": waiting,
            "data_dir": str(paths.root),
            "audio_retention_days": state.settings.get().audio_retention_days,
        }

    @app.get("/api/settings")
    def get_settings() -> dict:
        return state.settings.get().model_dump()

    @app.patch("/api/settings")
    def patch_settings(patch: dict[str, Any]) -> dict:
        before = state.settings.get()
        try:
            after = state.settings.update(patch)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        updated = after.model_dump()
        if (before.ai, before.local_model) != (after.ai, after.local_model):
            if after.ai != "local":
                threading.Thread(target=_stop_local_model, daemon=True).start()
            pipeline.retry_waiting_for_key()
        if state.desktop:
            state.desktop.settings_changed()
        return updated

    # ---- the local model ----------------------------------------------------

    def _stop_local_model() -> None:
        with state.local.gpu_lock:  # waits for an answer in progress
            state.local.release()

    @app.get("/api/local-ai")
    def local_ai() -> dict:
        s = state.settings.get()
        return state.local.store.status() | {"ai": s.ai, "model": s.local_model}

    @app.post("/api/local-ai/download")
    def local_ai_download(body: LocalModelIn) -> dict:
        try:
            state.local.store.start_download(body.model)
        except LocalAIError as e:
            raise HTTPException(409, str(e)) from e
        return local_ai()

    @app.post("/api/local-ai/cancel")
    def local_ai_cancel() -> dict:
        state.local.store.cancel()
        return local_ai()

    @app.delete("/api/local-ai/models/{model}")
    def local_ai_remove(model: str) -> dict:
        if model not in LOCAL_MODELS:
            raise HTTPException(404, "That isn't one of the models Daybook offers.")
        if state.local.server.model == model:
            _stop_local_model()
        try:
            freed = state.local.store.remove(model)
        except LocalAIError as e:
            raise HTTPException(409, str(e)) from e
        except OSError as e:
            raise HTTPException(409, f"Couldn't remove the model: {e.strerror or e}") from e
        return local_ai() | {"freed_bytes": freed}

    @app.put("/api/api-key")
    def set_key(body: ApiKeyIn) -> dict:
        key = body.key.strip()
        if not key.startswith("sk-ant-"):
            raise HTTPException(422, "That doesn't look like a Claude API key (they start with sk-ant-).")
        credentials.set_api_key(key)
        resumed = pipeline.retry_waiting_for_key()
        return {"api_key": credentials.describe_key(key), "resumed": resumed}

    @app.delete("/api/api-key")
    def clear_key() -> dict:
        credentials.clear_api_key()
        return {"api_key": None}

    @app.post("/api/api-key/test")
    def test_key() -> dict:
        import anthropic

        try:
            client = state.pipeline.llm.client()
            client.models.retrieve(state.settings.get().models.understanding)
            return {"ok": True, "message": "The key works."}
        except Exception as e:  # report any failure as a message
            if isinstance(e, anthropic.AuthenticationError):
                msg = "Claude rejected this key."
            elif isinstance(e, anthropic.NotFoundError):
                msg = "The key works, but the chosen model wasn't found."
            elif isinstance(e, anthropic.APIConnectionError):
                msg = "Couldn't reach Claude. Check your internet connection."
            else:
                msg = str(e)
            return {"ok": False, "message": msg}

    @app.post("/api/open-data-folder")
    def open_data_folder() -> dict:
        import os
        import subprocess
        import sys

        if sys.platform == "win32":
            os.startfile(paths.root)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(paths.root)])
        return {"ok": True}

    @app.get("/api/microphones")
    def microphones() -> list[dict]:
        return list_input_devices()

    # ---- recording --------------------------------------------------------

    @app.get("/api/recording")
    def recording_status() -> dict:
        return recorder.status()

    @app.post("/api/recording/start")
    def recording_start() -> dict:
        try:
            return start_recording(state)
        except RecordingProblem as e:
            raise HTTPException(e.status, str(e)) from e

    @app.post("/api/recording/stop")
    def recording_stop() -> dict:
        try:
            return {"entry_id": stop_recording(state)}
        except RecordingProblem as e:
            raise HTTPException(e.status, str(e)) from e

    @app.post("/api/recording/discard")
    def recording_discard() -> dict:
        recorder.cancel()
        if state.desktop:
            state.desktop.recording_changed(False)
        return recorder.status()

    # ---- entries ----------------------------------------------------------

    @app.post("/api/entries/upload")
    async def upload(file: UploadFile = File(...), last_modified: int | None = Form(None)) -> dict:
        name = Path(file.filename or "voice memo").name
        with tempfile.NamedTemporaryFile(dir=paths.tmp, suffix=Path(name).suffix, delete=False) as tmp:
            shutil.copyfileobj(file.file, tmp)
            tmp_path = Path(tmp.name)
        modified = (
            datetime.fromtimestamp(last_modified / 1000).astimezone() if last_modified else None
        )
        try:
            entry_id = from_upload(
                db, paths, tmp_path, name, modified, state.settings.get().audio_retention_days
            )
        except IngestError as e:
            raise HTTPException(422, str(e)) from e
        finally:
            tmp_path.unlink(missing_ok=True)
        pipeline.enqueue(entry_id)
        return {"entry_id": entry_id}

    @app.get("/api/today")
    def today(day: str | None = None) -> dict:
        d = date.fromisoformat(day) if day else date.today()
        entries = db.all(
            "SELECT * FROM entries WHERE local_date = ? AND deleted_at IS NULL ORDER BY recorded_at",
            (d.isoformat(),),
        )
        topics = db.all(
            """SELECT t.id, t.name, t.kind, count(*) AS mentions,
                      (t.created_by_entry IN (SELECT id FROM entries WHERE local_date = :d)) AS is_new
               FROM entry_topics et JOIN topics t ON t.id = et.topic_id
               JOIN entries e ON e.id = et.entry_id
               WHERE e.local_date = :d AND e.deleted_at IS NULL AND t.deleted_at IS NULL
               GROUP BY t.id ORDER BY mentions DESC, t.name""",
            {"d": d.isoformat()},
        )
        return {
            "date": d.isoformat(),
            "entries": [_entry_summary(db, e) for e in entries],
            "topics": topics,
            "followups": followups_mod.pending(db),
            "open_todos": todos_mod.open_todos(db, limit=6),
            "open_todo_count": len(todos_mod.open_todos(db)),
        }

    @app.get("/api/entries")
    def list_entries(days: int = 30) -> list[dict]:
        since = (date.today() - timedelta(days=days)).isoformat()
        rows = db.all(
            "SELECT * FROM entries WHERE local_date >= ? AND deleted_at IS NULL ORDER BY recorded_at DESC",
            (since,),
        )
        return [_entry_summary(db, e) for e in rows]

    @app.get("/api/entries/{entry_id}")
    def get_entry(entry_id: str) -> dict:
        e = db.one("SELECT * FROM entries WHERE id = ?", (entry_id,))
        if e is None:
            raise HTTPException(404, "No such entry.")
        topics = db.all(
            """SELECT t.id, t.name, t.kind, p.name AS parent, et.excerpt, et.start_s,
                      (SELECT count(*) FROM entry_topics x JOIN entries xe ON xe.id = x.entry_id
                        WHERE x.topic_id = t.id AND xe.deleted_at IS NULL) AS entry_count
               FROM entry_topics et JOIN topics t ON t.id = et.topic_id
               LEFT JOIN topics p ON p.id = t.parent_id
               WHERE et.entry_id = ? AND t.deleted_at IS NULL
               ORDER BY t.kind = 'person', entry_count DESC""",
            (entry_id,),
        )
        related = db.all(
            """SELECT e.id, e.title, e.recorded_at, count(*) AS shared
               FROM entry_topics a JOIN entry_topics b ON a.topic_id = b.topic_id AND b.entry_id != a.entry_id
               JOIN entries e ON e.id = b.entry_id
               WHERE a.entry_id = ? AND e.deleted_at IS NULL AND e.title IS NOT NULL
               GROUP BY e.id ORDER BY shared DESC, e.recorded_at DESC LIMIT 4""",
            (entry_id,),
        )
        out = _entry_summary(db, e) | {
            "language": e["language"],
            "key_points": e["key_points"] or [],
            "people": e["people"] or [],
            "corrections": e["corrections"] or [],
            "transcript": e["transcript"] or e["transcript_raw"],
            "has_audio": bool(e["audio_path"]) and not e["audio_deleted_at"],
            "audio_expires_at": e["audio_expires_at"],
            "audio_deleted_at": e["audio_deleted_at"],
            "deleted_at": e["deleted_at"],
            "segments": db.all(
                "SELECT idx, text, start_s, end_s FROM entry_segments WHERE entry_id = ? ORDER BY idx",
                (entry_id,),
            ),
            "topics": topics,
            "todos": db.all(
                f"SELECT {todos_mod.FIELDS} {todos_mod.JOINS} WHERE t.entry_id = ? AND t.deleted_at IS NULL"
                " ORDER BY t.id",
                (entry_id,),
            ),
            "followups": followups_mod.for_entry(db, entry_id),
            "related": related,
        }
        return out

    @app.patch("/api/entries/{entry_id}")
    def patch_entry(entry_id: str, body: EntryPatch) -> dict:
        e = db.one("SELECT id FROM entries WHERE id = ?", (entry_id,))
        if e is None:
            raise HTTPException(404, "No such entry.")
        fields: dict[str, Any] = {}
        if body.title is not None:
            fields["title"] = body.title.strip()
        if body.summary is not None:
            fields["summary"] = body.summary.strip()
        suggestions: list[dict] = []
        if body.segments is not None:
            before = {
                r["idx"]: r["text"]
                for r in db.all("SELECT idx, text FROM entry_segments WHERE entry_id = ?", (entry_id,))
            }
            suggestions = learn_mod.vocabulary_suggestions(
                db, [(before[s.idx], s.text) for s in body.segments if s.idx in before]
            )
            with db.write() as conn:
                for seg in body.segments:
                    conn.execute(
                        "UPDATE entry_segments SET text = ? WHERE entry_id = ? AND idx = ?",
                        (seg.text.strip(), entry_id, seg.idx),
                    )
            texts = db.all("SELECT text FROM entry_segments WHERE entry_id = ? ORDER BY idx", (entry_id,))
            fields["transcript"] = " ".join(t["text"] for t in texts)
            fields["transcript_edited_at"] = now_iso()
        db.update_entry(entry_id, **fields)
        state.mirror.write_entry(entry_id)
        pipeline.reindex(entry_id)
        return get_entry(entry_id) | {"vocabulary_suggestions": suggestions}

    @app.post("/api/entries/{entry_id}/retry")
    def retry(entry_id: str) -> dict:
        pipeline.enqueue(entry_id)
        return {"ok": True}

    @app.post("/api/entries/{entry_id}/refile")
    def refile(entry_id: str) -> dict:
        """Re-run summary and topic filing (e.g. after editing the transcript)."""
        db.update_entry(entry_id, refile_requested_at=now_iso())
        pipeline.enqueue(entry_id)
        return {"ok": True}

    @app.delete("/api/entries/{entry_id}")
    def trash_entry(entry_id: str) -> dict:
        """Moves the entry to Trash. Nothing is deleted; it can be restored."""
        db.update_entry(entry_id, deleted_at=now_iso())
        state.mirror.remove_entry(entry_id)
        pipeline.vectors.invalidate()
        return {"ok": True, "trashed": entry_id}

    @app.post("/api/entries/{entry_id}/restore")
    def restore_entry(entry_id: str) -> dict:
        db.update_entry(entry_id, deleted_at=None)
        state.mirror.write_entry(entry_id)
        pipeline.vectors.invalidate()
        return {"ok": True}

    @app.get("/api/entries/{entry_id}/audio")
    def entry_audio(entry_id: str):
        e = db.one("SELECT audio_path, audio_deleted_at FROM entries WHERE id = ?", (entry_id,))
        if not e or not e["audio_path"] or e["audio_deleted_at"]:
            raise HTTPException(404, "No audio for this entry.")
        path = paths.audio_file(e["audio_path"])
        if path is None or not path.exists():
            raise HTTPException(404, "The audio file is missing.")
        media = {".ogg": "audio/ogg", ".m4a": "audio/mp4", ".mp3": "audio/mpeg", ".wav": "audio/wav"}
        return FileResponse(path, media_type=media.get(path.suffix.lower(), "application/octet-stream"))

    # ---- to-dos -----------------------------------------------------------

    def _todo_call(fn, *args, **kwargs) -> dict:
        try:
            result = fn(*args, **kwargs)
        except todos_mod.TodoError as e:
            raise HTTPException(422, str(e)) from e
        if result is None:
            raise HTTPException(404, "No such to-do.")
        if result.get("entry_id"):
            state.mirror.write_entry(result["entry_id"])
        return result

    @app.get("/api/todos")
    def todos() -> dict:
        return todos_mod.overview(db)

    @app.post("/api/todos")
    def add_todo(body: TodoIn) -> dict:
        return _todo_call(todos_mod.create, db, **body.model_dump())

    @app.patch("/api/todos/{todo_id}")
    def patch_todo(todo_id: int, body: TodoPatch) -> dict:
        return _todo_call(todos_mod.update, db, todo_id, body.model_dump(include=body.model_fields_set))

    @app.post("/api/todos/{todo_id}/suggestion")
    def answer_suggestion(todo_id: int, body: SuggestionAnswer) -> dict:
        return _todo_call(todos_mod.resolve_suggestion, db, todo_id, body.accept)

    @app.delete("/api/todos/{todo_id}")
    def delete_todo(todo_id: int) -> dict:
        todos_mod.delete(db, todo_id)
        return _todo_call(todos_mod.get, db, todo_id)

    @app.post("/api/todos/{todo_id}/restore")
    def restore_todo(todo_id: int) -> dict:
        return _todo_call(todos_mod.restore, db, todo_id)

    # ---- follow-up questions -------------------------------------------------

    @app.post("/api/followups/{followup_id}")
    def answer_followup(followup_id: int, body: FollowupAnswer) -> dict:
        try:
            if body.skip:
                return followups_mod.skip(db, followup_id)
            return followups_mod.answer(db, followup_id, body.answer or "")
        except followups_mod.FollowupError as e:
            raise HTTPException(409, str(e)) from e

    @app.post("/api/entries/{entry_id}/followups/finish")
    def finish_followups(entry_id: str) -> dict:
        if db.one("SELECT id FROM entries WHERE id = ?", (entry_id,)) is None:
            raise HTTPException(404, "No such entry.")
        refiling = followups_mod.finish(db, entry_id)
        if refiling:
            # Understand the entry again with the answers included.
            db.update_entry(entry_id, refile_requested_at=now_iso())
            pipeline.enqueue(entry_id)
        state.mirror.write_entry(entry_id)
        return {"refiling": refiling}

    @app.post("/api/followups/voice/start")
    def start_voice_answer() -> dict:
        if recorder.is_recording:
            raise HTTPException(409, "Something is already being recorded.")
        try:
            recorder.start(state.settings.get().microphone)
        except Exception as e:
            raise HTTPException(409, f"Couldn't open the microphone: {e}") from e
        return recorder.status()

    @app.post("/api/followups/voice/stop")
    def stop_voice_answer() -> dict:
        """Transcribe a spoken answer. Only the text is kept; the clip is removed."""
        rec = recorder.stop()
        if rec is None:
            raise HTTPException(409, "Nothing is being recorded.")
        try:
            if rec.duration_s < 0.5:
                return {"text": ""}
            return {"text": pipeline.transcribe_clip(rec.wav_path)}
        except Exception as e:
            log.exception("Couldn't transcribe a spoken answer")
            raise HTTPException(500, f"Couldn't transcribe your answer: {e}") from e
        finally:
            rec.wav_path.unlink(missing_ok=True)

    # ---- mood -------------------------------------------------------------------

    @app.get("/api/mood")
    def mood(days: int = 28) -> dict:
        return mood_mod.overview(db, max(7, min(days, 366)))

    # ---- rollups ----------------------------------------------------------------

    def _rollup_call(fn, *args):
        try:
            result = fn(*args)
        except RollupError as e:
            raise HTTPException(422, str(e)) from e
        except NoApiKey as e:
            raise HTTPException(409, str(e)) from e
        except LLMError as e:
            raise HTTPException(502, str(e)) from e
        if result is None:
            raise HTTPException(404, "No such rollup.")
        return result

    @app.get("/api/rollups")
    def rollups() -> list[dict]:
        return state.rollups.list()

    @app.get("/api/rollups/periods")
    def rollup_periods() -> list[dict]:
        out = []
        for p in rollups_mod.quick_periods(date.today()):
            est = state.rollups.estimate(p["kind"], p["start"], p["end"])
            # A finished week or month written already opens instead ("so far" ones can grow).
            existing = p["kind"] != "custom" and db.one(
                "SELECT id FROM rollups WHERE kind = ? AND start_date = ? AND end_date = ? AND deleted_at IS NULL"
                " ORDER BY id DESC LIMIT 1",
                (p["kind"], p["start"].isoformat(), est["end"]),
            )
            out.append({**p, "start": p["start"].isoformat(), "end": est["end"], "estimate": est,
                        "existing_id": existing["id"] if existing else None})
        return out

    @app.get("/api/rollups/estimate")
    def rollup_estimate(start: date, end: date, kind: Literal["weekly", "monthly", "custom"] = "custom") -> dict:
        if end < start:
            raise HTTPException(422, "The end date is before the start date.")
        return state.rollups.estimate(kind, start, end)

    @app.get("/api/rollups/{rollup_id}")
    def rollup(rollup_id: int) -> dict:
        return _rollup_call(state.rollups.get, rollup_id)

    @app.post("/api/rollups")
    def write_rollup(body: RollupIn) -> dict:
        return _rollup_call(state.rollups.write, body.kind, body.start, body.end)

    @app.post("/api/rollups/{rollup_id}/rewrite")
    def rewrite_rollup(rollup_id: int) -> dict:
        return _rollup_call(state.rollups.rewrite, rollup_id)

    # ---- tidy up ----------------------------------------------------------------

    def _refresh_topic_notes(payload: dict) -> None:
        ids = {payload.get("target"), payload.get("topic"), payload.get("parent")}
        ids |= {m["id"] for m in payload.get("members", [])}
        for topic_id in ids - {None}:
            try:
                state.mirror.write_topic(topic_id)
            except Exception:
                log.exception("Couldn't update the note for topic %s", topic_id)

    @app.get("/api/tidy")
    def tidy_state() -> dict:
        return tidy_mod.current(db) | {"history": tidy_mod.history(db)}

    @app.post("/api/tidy/review")
    def tidy_review() -> dict:
        try:
            saved = tidy_mod.review(db, pipeline.llm, state.settings.get().models.rollups)
        except NoApiKey as e:
            raise HTTPException(409, str(e)) from e
        except LLMError as e:
            raise HTTPException(502, str(e)) from e
        return saved | {"history": tidy_mod.history(db)}

    @app.post("/api/tidy/apply")
    def tidy_apply(body: TidyApply) -> dict:
        results = tidy_mod.apply(db, body.indexes)
        for r in results:
            if "id" in r:
                _refresh_topic_notes(db.one("SELECT payload FROM operations WHERE id = ?", (r["id"],))["payload"])
        return {"results": results} | tidy_mod.current(db) | {"history": tidy_mod.history(db)}

    @app.post("/api/operations/{operation_id}/undo")
    def undo_operation(operation_id: int) -> dict:
        try:
            result = tidy_mod.undo(db, operation_id)
        except tidy_mod.TidyError as e:
            raise HTTPException(409, str(e)) from e
        _refresh_topic_notes(db.one("SELECT payload FROM operations WHERE id = ?", (operation_id,))["payload"])
        return result | {"history": tidy_mod.history(db)}

    # ---- trash ------------------------------------------------------------------

    @app.get("/api/trash")
    def trash() -> dict:
        return trash_mod.contents(db)

    @app.post("/api/trash/restore")
    def trash_restore(body: TrashItem) -> dict:
        trash_mod.restore(db, body.kind, body.id)
        if body.kind == "entry":
            state.mirror.write_entry(str(body.id))
            pipeline.vectors.invalidate()
        return trash_mod.contents(db)

    @app.post("/api/trash/delete")
    def trash_delete(body: TrashDelete) -> dict:
        """Delete items in Trash for good. The UI asks you first; this insists on it too."""
        if not body.confirm:
            raise HTTPException(400, "Deleting for good needs confirmation.")
        n = trash_mod.delete_forever(db, paths, [(i.kind, i.id) for i in body.items])
        pipeline.vectors.invalidate()
        return {"deleted": n} | trash_mod.contents(db)

    @app.post("/api/trash/empty")
    def trash_empty(body: TrashDelete) -> dict:
        if not body.confirm:
            raise HTTPException(400, "Emptying Trash needs confirmation.")
        n = trash_mod.delete_forever(db, paths, trash_mod.everything(db))
        pipeline.vectors.invalidate()
        return {"deleted": n} | trash_mod.contents(db)

    # ---- saved UI state (e.g. your graph layout) -----------------------------

    UI_STATE_KEYS = {"graph_layout"}

    def _ui_key(key: str) -> str:
        if key not in UI_STATE_KEYS:
            raise HTTPException(404, "Unknown setting.")
        return key

    @app.get("/api/ui-state/{key}")
    def get_ui_state(key: str) -> dict:
        row = db.one("SELECT value FROM app_state WHERE key = ?", (_ui_key(key),))
        return {"value": json.loads(row["value"]) if row else None}

    @app.put("/api/ui-state/{key}")
    def put_ui_state(key: str, body: dict[str, Any]) -> dict:
        value = json.dumps(body.get("value"))
        with db.write() as conn:
            conn.execute(
                "INSERT INTO app_state(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (_ui_key(key), value),
            )
        return {"value": body.get("value")}

    @app.delete("/api/ui-state/{key}")
    def delete_ui_state(key: str) -> dict:
        with db.write() as conn:
            conn.execute("DELETE FROM app_state WHERE key = ?", (_ui_key(key),))
        return {"value": None}

    # ---- search -------------------------------------------------------------

    @app.post("/api/search/warm")
    def warm_search() -> dict:
        """The Search page calls this on open, so the model is loaded by the first query."""

        def warm() -> None:
            try:
                embedder = pipeline.embedder()
                embedder.embed_query("warm up")
                pipeline.vectors.load(embedder.name)
            except Exception:
                log.exception("Couldn't warm up search")

        threading.Thread(target=warm, name="warm-search", daemon=True).start()
        return {"ok": True}

    @app.get("/api/search")
    def search_notes(
        q: str,
        exact: bool = False,
        days: int | None = None,
        topic_id: int | None = None,
        mood: str | None = None,
        has_todos: bool = False,
    ) -> dict:
        return search(
            db, None if exact else pipeline.embedder(), pipeline.vectors, q, exact=exact,
            filters=Filters(days=days, topic_id=topic_id, mood=mood, has_todos=has_todos),
        )

    # ---- topics -------------------------------------------------------------

    @app.get("/api/topics")
    def topics(days: int | None = None) -> list[dict]:
        return topics_mod.list_topics(db, days)

    @app.get("/api/topics/graph")
    def topic_graph(days: int | None = None) -> dict:
        return topics_mod.graph(db, days)

    @app.get("/api/topics/{topic_id}")
    def topic(topic_id: int) -> dict:
        t = topics_mod.detail(db, topic_id)
        if t is None:
            raise HTTPException(404, "No such topic.")
        return t

    @app.patch("/api/topics/{topic_id}")
    def patch_topic(topic_id: int, body: TopicPatch) -> dict:
        given = body.model_fields_set
        try:
            return topics_mod.update(
                db, state.mirror, topic_id,
                name=body.name if "name" in given else None,
                parent_id=body.parent_id if "parent_id" in given else "unchanged",
                description=body.description if "description" in given else None,
                kind=body.kind if "kind" in given else None,
            )
        except topics_mod.TopicError as e:
            raise HTTPException(422, str(e)) from e

    @app.post("/api/topics/{topic_id}/summary")
    def summarize_topic(topic_id: int) -> dict:
        try:
            t = topics_mod.summarize(
                db, pipeline.llm, model=state.settings.get().models.topics, topic_id=topic_id
            )
        except topics_mod.TopicError as e:
            raise HTTPException(404, str(e)) from e
        except (NoApiKey, LLMError) as e:
            raise HTTPException(409, str(e)) from e
        state.mirror.write_topic(topic_id)
        return t

    # ---- chat ---------------------------------------------------------------

    @app.get("/api/chats")
    def chats() -> list[dict]:
        return state.chat.list_chats()

    @app.post("/api/chats/ask")
    def ask(body: AskIn) -> dict:
        try:
            return state.chat.ask(body.chat_id, body.question)
        except ChatBusy as e:
            raise HTTPException(409, str(e)) from e
        except ValueError as e:
            raise HTTPException(422, str(e)) from e

    @app.get("/api/chats/{chat_id}")
    def chat(chat_id: int) -> dict:
        c = state.chat.get_chat(chat_id)
        if c is None:
            raise HTTPException(404, "No such chat.")
        return c

    @app.patch("/api/chats/{chat_id}")
    def patch_chat(chat_id: int, body: ChatPatch) -> dict:
        fields: dict[str, Any] = {}
        if body.title is not None and body.title.strip():
            fields["title"] = body.title.strip()
        if body.pinned is not None:
            fields["pinned"] = int(body.pinned)
        state.chat.update_chat(chat_id, **fields)
        return chat(chat_id)

    @app.delete("/api/chats/{chat_id}")
    def trash_chat(chat_id: int) -> dict:
        """Moves the chat to Trash; it can be restored."""
        state.chat.update_chat(chat_id, deleted_at=now_iso())
        return {"ok": True, "trashed": chat_id}

    @app.post("/api/chats/{chat_id}/restore")
    def restore_chat(chat_id: int) -> dict:
        state.chat.update_chat(chat_id, deleted_at=None)
        return {"ok": True}

    # ---- vocabulary -------------------------------------------------------

    @app.get("/api/vocabulary")
    def vocabulary() -> list[dict]:
        return db.all("SELECT * FROM vocabulary ORDER BY term COLLATE NOCASE")

    @app.post("/api/vocabulary")
    def add_vocabulary(body: VocabIn) -> dict:
        term = body.term.strip()
        if not term:
            raise HTTPException(422, "Enter a word or name.")
        sounds = [s.strip() for s in body.sounds_like if s.strip()]
        with db.write() as conn:
            conn.execute(
                "INSERT INTO vocabulary(term, sounds_like, note, created_at) VALUES (?, ?, ?, ?)"
                " ON CONFLICT(term) DO UPDATE SET sounds_like = excluded.sounds_like, note = excluded.note",
                (term, to_json(sounds), (body.note or "").strip() or None, now_iso()),
            )
        return db.one("SELECT * FROM vocabulary WHERE term = ? COLLATE NOCASE", (term,))

    @app.post("/api/vocabulary/learn")
    def learn_vocabulary(body: LearnIn) -> dict:
        if not body.heard.strip() or not body.corrected.strip():
            raise HTTPException(422, "Both the heard and corrected words are needed.")
        return learn_mod.learn(db, body.heard, body.corrected)

    @app.delete("/api/vocabulary/{vocab_id}")
    def remove_vocabulary(vocab_id: int) -> dict:
        # A vocabulary word is a setting, not journal content; removing it is undoable by re-adding.
        row = db.one("SELECT * FROM vocabulary WHERE id = ?", (vocab_id,))
        with db.write() as conn:
            conn.execute("DELETE FROM vocabulary WHERE id = ?", (vocab_id,))
        return {"ok": True, "removed": row}

    # ---- backup -----------------------------------------------------------

    def _backup_folder() -> Path:
        folder = state.settings.get().backup.folder
        if not folder:
            raise HTTPException(409, "Choose a backup folder first.")
        return Path(folder)

    @app.get("/api/backup")
    def backup_status() -> dict:
        out = backup_mod.status(db, state.settings)
        out["pending_restore"] = backup_mod.pending_restore(paths)
        out["restore_failed"] = backup_mod.restore_failure(paths)
        out["can_browse"] = bool(state.desktop and state.desktop.has_window)
        return out

    @app.post("/api/backup/choose-folder")
    def backup_choose_folder() -> dict:
        if not (state.desktop and state.desktop.has_window):
            raise HTTPException(409, "Type the folder's path instead.")
        folder = state.desktop.choose_folder()
        if folder:
            state.settings.update({"backup": {"folder": folder}})
        return {"folder": folder}

    @app.post("/api/backup/run")
    def backup_run() -> dict:
        s = state.settings.get().backup
        try:
            return backup_mod.create(db, paths, _backup_folder(), s.include_audio, s.keep)
        except backup_mod.BackupError as e:
            raise HTTPException(422, str(e)) from e

    @app.post("/api/backup/restore")
    def backup_restore(body: RestoreIn) -> dict:
        if not body.confirm:
            raise HTTPException(400, "Restoring needs confirmation.")
        if not backup_mod.NAME_RE.match(body.name):
            raise HTTPException(422, "That isn't one of Daybook's backups.")
        target = _backup_folder() / body.name
        if not target.is_file():
            raise HTTPException(404, "That backup isn't in the folder any more.")
        try:
            manifest = backup_mod.stage_restore(paths, target)
        except backup_mod.BackupError as e:
            raise HTTPException(422, str(e)) from e
        return {"manifest": manifest, "can_restart": bool(state.desktop and state.desktop.can_restart)}

    @app.post("/api/backup/restore/cancel")
    def backup_restore_cancel() -> dict:
        backup_mod.cancel_restore(paths)
        return {"ok": True}

    @app.post("/api/backup/restore/dismiss")
    def backup_restore_dismiss() -> dict:
        backup_mod.clear_restore_failure(paths)
        return {"ok": True}

    # ---- the desktop: window, tray, hotkey ---------------------------------

    @app.get("/api/desktop")
    def desktop_status() -> dict:
        if not state.desktop:
            return {"platform": sys.platform, "has_window": False, "tray": False, "hotkey": "unavailable", "can_restart": False}
        return state.desktop.status()

    @app.post("/api/app/restart")
    def app_restart() -> dict:
        if not (state.desktop and state.desktop.can_restart):
            raise HTTPException(409, "Close Daybook and open it again.")
        state.desktop.restart()
        return {"ok": True}

    # ---- usage ------------------------------------------------------------

    @app.get("/api/usage")
    def usage() -> list[dict]:
        return db.all(
            "SELECT substr(created_at, 1, 7) AS month, task, model, count(*) AS calls,"
            " sum(input_tokens) AS input_tokens, sum(output_tokens) AS output_tokens,"
            " sum(cache_read_tokens) AS cache_read_tokens, sum(cache_write_tokens) AS cache_write_tokens"
            " FROM llm_calls GROUP BY month, task, model ORDER BY month DESC"
        )

    # ---- the UI -----------------------------------------------------------

    if (WEB_DIR / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=WEB_DIR / "assets"), name="assets")

        @app.get("/{path:path}")
        def spa(path: str):
            candidate = (WEB_DIR / path).resolve()
            if path and candidate.is_file() and WEB_DIR.resolve() in candidate.parents:
                return FileResponse(candidate)
            # The page itself must never be cached, or an updated UI won't load.
            return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    return app
