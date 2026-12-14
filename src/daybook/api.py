"""The local HTTP API the Daybook window talks to.

Bound to 127.0.0.1 only. Every request must carry the per-launch token (header
``X-Daybook-Token``, or ``?token=`` for media URLs) and a localhost Host header,
so web pages open in a browser can't reach it.
"""

from __future__ import annotations

import logging
import secrets as pysecrets
import shutil
import tempfile
import threading
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__, credentials
from . import topics as topics_mod
from .chat import ChatBusy, ChatService
from .config import Paths, SettingsStore
from .db import Database, now_iso, to_json
from .ingest import IngestError, from_recording, from_upload
from .llm import LLMError, NoApiKey
from .mirror import Mirror
from .pipeline import ACTIVE, Pipeline
from .recorder import Recorder, list_input_devices
from .search import Filters, search

log = logging.getLogger(__name__)

WEB_DIR = Path(__file__).parent / "web"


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


# ---- request bodies -------------------------------------------------------


class ApiKeyIn(BaseModel):
    key: str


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
        if request.url.path.startswith("/api/"):
            token = request.headers.get("x-daybook-token") or request.query_params.get("token")
            if not token or not pysecrets.compare_digest(token, state.token):
                return JSONResponse({"detail": "Missing or wrong token"}, status_code=401)
        return await call_next(request)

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
        return {
            "version": __version__,
            "api_key": credentials.describe_key(credentials.get_api_key()),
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
        try:
            return state.settings.update(patch).model_dump()
        except ValueError as e:
            raise HTTPException(422, str(e)) from e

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
            recorder.start(state.settings.get().microphone)
        except Exception as e:
            recorder.last_error = f"Couldn't open the microphone: {e}"
            raise HTTPException(409, recorder.last_error) from e
        return recorder.status()

    @app.post("/api/recording/stop")
    def recording_stop() -> dict:
        rec = recorder.stop()
        if rec is None:
            raise HTTPException(409, "Nothing is being recorded.")
        try:
            entry_id = from_recording(
                db, paths, rec.wav_path, rec.started_at, state.settings.get().audio_retention_days
            )
        except IngestError as e:
            raise HTTPException(422, str(e)) from e
        pipeline.enqueue(entry_id)
        return {"entry_id": entry_id}

    @app.post("/api/recording/discard")
    def recording_discard() -> dict:
        recorder.cancel()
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
            "open_todos": _open_todos(limit=6),
            "open_todo_count": db.one(
                "SELECT count(*) AS n FROM todos t JOIN entries e ON e.id = t.entry_id"
                " WHERE t.done_at IS NULL AND t.deleted_at IS NULL AND e.deleted_at IS NULL"
            )["n"],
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
                "SELECT id, text, due_date, done_at FROM todos WHERE entry_id = ? AND deleted_at IS NULL ORDER BY id",
                (entry_id,),
            ),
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
        if body.segments is not None:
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
        return get_entry(entry_id)

    @app.post("/api/entries/{entry_id}/retry")
    def retry(entry_id: str) -> dict:
        pipeline.enqueue(entry_id)
        return {"ok": True}

    @app.post("/api/entries/{entry_id}/refile")
    def refile(entry_id: str) -> dict:
        """Re-run summary and topic filing (e.g. after editing the transcript)."""
        db.update_entry(entry_id, title=None)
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
        path = paths.root / e["audio_path"]
        if not path.exists():
            raise HTTPException(404, "The audio file is missing.")
        media = {".ogg": "audio/ogg", ".m4a": "audio/mp4", ".mp3": "audio/mpeg", ".wav": "audio/wav"}
        return FileResponse(path, media_type=media.get(path.suffix.lower(), "application/octet-stream"))

    # ---- to-dos -----------------------------------------------------------

    def _open_todos(limit: int | None = None) -> list[dict]:
        sql = (
            "SELECT t.id, t.text, t.due_date, t.entry_id, e.recorded_at, tp.name AS topic"
            " FROM todos t JOIN entries e ON e.id = t.entry_id LEFT JOIN topics tp ON tp.id = t.topic_id"
            " WHERE t.done_at IS NULL AND t.deleted_at IS NULL AND e.deleted_at IS NULL"
            " ORDER BY t.due_date IS NULL, t.due_date, e.recorded_at DESC"
        )
        if limit:
            sql += f" LIMIT {int(limit)}"
        return db.all(sql)

    @app.get("/api/todos")
    def todos() -> list[dict]:
        return _open_todos()

    @app.patch("/api/todos/{todo_id}")
    def patch_todo(todo_id: int, body: TodoPatch) -> dict:
        row = db.one("SELECT * FROM todos WHERE id = ?", (todo_id,))
        if row is None:
            raise HTTPException(404, "No such to-do.")
        with db.write() as conn:
            if body.done is not None:
                conn.execute("UPDATE todos SET done_at = ? WHERE id = ?", (now_iso() if body.done else None, todo_id))
            if body.text is not None and body.text.strip():
                conn.execute("UPDATE todos SET text = ? WHERE id = ?", (body.text.strip(), todo_id))
        if row["entry_id"]:
            state.mirror.write_entry(row["entry_id"])
        return db.one("SELECT id, text, due_date, done_at FROM todos WHERE id = ?", (todo_id,))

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

    @app.delete("/api/vocabulary/{vocab_id}")
    def remove_vocabulary(vocab_id: int) -> dict:
        # A vocabulary word is a setting, not journal content; removing it is undoable by re-adding.
        row = db.one("SELECT * FROM vocabulary WHERE id = ?", (vocab_id,))
        with db.write() as conn:
            conn.execute("DELETE FROM vocabulary WHERE id = ?", (vocab_id,))
        return {"ok": True, "removed": row}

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
