"""SQLite storage: the single source of truth.

Schema changes are numbered migrations in ``MIGRATIONS``. Each runs once, in
order, and the current version is kept in ``PRAGMA user_version``. Never edit a
migration that has shipped; add a new one instead.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

MIGRATIONS: list[str] = [
    # 1: core loop (phase 1)
    """
    CREATE TABLE entries (
        id                TEXT PRIMARY KEY,
        created_at        TEXT NOT NULL,
        recorded_at       TEXT NOT NULL,          -- ISO 8601 with local offset
        local_date        TEXT NOT NULL,          -- YYYY-MM-DD in local time
        source            TEXT NOT NULL,          -- 'mic' | 'upload'
        original_filename TEXT,
        audio_path        TEXT,                   -- relative to the data folder
        audio_expires_at  TEXT,
        audio_deleted_at  TEXT,
        duration_s        REAL,
        waveform          TEXT,                   -- JSON list of 0..1 peaks
        status            TEXT NOT NULL,          -- see pipeline.STATUSES
        failed_stage      TEXT,
        error             TEXT,
        language          TEXT,
        transcript_raw    TEXT,                   -- straight from the model
        transcript        TEXT,                   -- after vocabulary corrections / edits
        words             TEXT,                   -- JSON [{text, start, end}]
        corrections       TEXT,                   -- JSON [{heard, corrected, reason}]
        transcript_edited_at TEXT,
        title             TEXT,
        summary           TEXT,
        key_points        TEXT,                   -- JSON list of strings
        mood_valence      INTEGER,                -- -2 .. +2
        mood_label        TEXT,
        people            TEXT,                   -- JSON list of names
        mirror_path       TEXT,                   -- Markdown mirror file, relative to notes/
        updated_at        TEXT NOT NULL,
        deleted_at        TEXT                    -- set when moved to Trash
    );
    CREATE INDEX entries_local_date ON entries(local_date);
    CREATE INDEX entries_status ON entries(status);

    CREATE TABLE entry_segments (
        entry_id  TEXT NOT NULL REFERENCES entries(id),
        idx       INTEGER NOT NULL,
        text      TEXT NOT NULL,
        start_s   REAL,
        end_s     REAL,
        PRIMARY KEY (entry_id, idx)
    );

    CREATE TABLE topics (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        name        TEXT NOT NULL,
        kind        TEXT NOT NULL DEFAULT 'topic', -- topic | person | place | project
        description TEXT,
        parent_id   INTEGER REFERENCES topics(id),
        summary     TEXT,
        created_at  TEXT NOT NULL,
        updated_at  TEXT NOT NULL,
        created_by_entry TEXT REFERENCES entries(id),
        mirror_path TEXT,
        archived_at TEXT,
        deleted_at  TEXT
    );
    CREATE UNIQUE INDEX topics_name ON topics(name COLLATE NOCASE) WHERE deleted_at IS NULL;

    CREATE TABLE topic_aliases (
        topic_id INTEGER NOT NULL REFERENCES topics(id),
        alias    TEXT NOT NULL COLLATE NOCASE,
        PRIMARY KEY (alias)
    );

    CREATE TABLE entry_topics (
        entry_id TEXT NOT NULL REFERENCES entries(id),
        topic_id INTEGER NOT NULL REFERENCES topics(id),
        excerpt  TEXT,
        start_s  REAL,
        end_s    REAL,
        PRIMARY KEY (entry_id, topic_id)
    );
    CREATE INDEX entry_topics_topic ON entry_topics(topic_id);

    CREATE TABLE topic_links (
        a_id   INTEGER NOT NULL REFERENCES topics(id),
        b_id   INTEGER NOT NULL REFERENCES topics(id),
        kind   TEXT NOT NULL DEFAULT 'cooccur',   -- cooccur | related
        weight REAL NOT NULL DEFAULT 1,
        PRIMARY KEY (a_id, b_id, kind),
        CHECK (a_id < b_id)
    );

    CREATE TABLE todos (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        entry_id   TEXT REFERENCES entries(id),
        text       TEXT NOT NULL,
        due_date   TEXT,
        topic_id   INTEGER REFERENCES topics(id),
        created_at TEXT NOT NULL,
        done_at    TEXT,
        deleted_at TEXT
    );
    CREATE INDEX todos_open ON todos(done_at, deleted_at);

    CREATE TABLE vocabulary (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        term        TEXT NOT NULL,
        sounds_like TEXT NOT NULL DEFAULT '[]',   -- JSON list of strings
        note        TEXT,
        created_at  TEXT NOT NULL
    );
    CREATE UNIQUE INDEX vocabulary_term ON vocabulary(term COLLATE NOCASE);

    CREATE TABLE operations (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        kind       TEXT NOT NULL,
        payload    TEXT NOT NULL,                 -- JSON, enough to undo
        created_at TEXT NOT NULL,
        undone_at  TEXT
    );

    CREATE TABLE llm_calls (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        entry_id      TEXT,
        task          TEXT NOT NULL,
        model         TEXT NOT NULL,
        input_tokens  INTEGER,
        output_tokens INTEGER,
        cache_read_tokens INTEGER,
        cache_write_tokens INTEGER,
        created_at    TEXT NOT NULL
    );

    CREATE VIRTUAL TABLE entries_fts USING fts5(
        title, summary, transcript, content='entries', content_rowid='rowid'
    );
    CREATE TRIGGER entries_fts_ai AFTER INSERT ON entries BEGIN
        INSERT INTO entries_fts(rowid, title, summary, transcript)
        VALUES (new.rowid, new.title, new.summary, new.transcript);
    END;
    CREATE TRIGGER entries_fts_ad AFTER DELETE ON entries BEGIN
        INSERT INTO entries_fts(entries_fts, rowid, title, summary, transcript)
        VALUES ('delete', old.rowid, old.title, old.summary, old.transcript);
    END;
    CREATE TRIGGER entries_fts_au AFTER UPDATE OF title, summary, transcript ON entries BEGIN
        INSERT INTO entries_fts(entries_fts, rowid, title, summary, transcript)
        VALUES ('delete', old.rowid, old.title, old.summary, old.transcript);
        INSERT INTO entries_fts(rowid, title, summary, transcript)
        VALUES (new.rowid, new.title, new.summary, new.transcript);
    END;
    """,
    # 2: search (segment keywords + meaning chunks), topic summaries, chat
    """
    ALTER TABLE entries ADD COLUMN indexed_at TEXT;

    CREATE VIRTUAL TABLE segments_fts USING fts5(
        text, content='entry_segments', content_rowid='rowid', tokenize='porter unicode61'
    );
    INSERT INTO segments_fts(rowid, text) SELECT rowid, text FROM entry_segments;
    CREATE TRIGGER segments_fts_ai AFTER INSERT ON entry_segments BEGIN
        INSERT INTO segments_fts(rowid, text) VALUES (new.rowid, new.text);
    END;
    CREATE TRIGGER segments_fts_ad AFTER DELETE ON entry_segments BEGIN
        INSERT INTO segments_fts(segments_fts, rowid, text) VALUES ('delete', old.rowid, old.text);
    END;
    CREATE TRIGGER segments_fts_au AFTER UPDATE OF text ON entry_segments BEGIN
        INSERT INTO segments_fts(segments_fts, rowid, text) VALUES ('delete', old.rowid, old.text);
        INSERT INTO segments_fts(rowid, text) VALUES (new.rowid, new.text);
    END;

    -- Passages embedded for meaning search: the entry summary, plus runs of
    -- consecutive transcript segments [seg_start, seg_end].
    CREATE TABLE chunks (
        id         INTEGER PRIMARY KEY,
        entry_id   TEXT NOT NULL REFERENCES entries(id),
        kind       TEXT NOT NULL,
        seg_start  INTEGER,
        seg_end    INTEGER,
        text       TEXT NOT NULL,
        model      TEXT NOT NULL,
        embedding  BLOB NOT NULL
    );
    CREATE INDEX chunks_entry ON chunks(entry_id);

    ALTER TABLE topics ADD COLUMN summary_mentions INTEGER;

    CREATE TABLE chats (
        id          INTEGER PRIMARY KEY,
        title       TEXT NOT NULL,
        pinned      INTEGER NOT NULL DEFAULT 0,
        created_at  TEXT NOT NULL,
        updated_at  TEXT NOT NULL,
        deleted_at  TEXT
    );
    -- content holds the exact API content blocks, so the conversation can be
    -- continued unchanged; text and citations are what the UI shows.
    CREATE TABLE chat_messages (
        id          INTEGER PRIMARY KEY,
        chat_id     INTEGER NOT NULL REFERENCES chats(id),
        role        TEXT NOT NULL,
        content     TEXT NOT NULL,
        display     TEXT,
        status      TEXT NOT NULL DEFAULT 'done',
        error       TEXT,
        created_at  TEXT NOT NULL
    );
    CREATE INDEX chat_messages_chat ON chat_messages(chat_id, id);
    """,
    # 3: follow-up questions, richer to-dos, rollups, tidy-up merges, saved UI state
    """
    -- To-dos can carry your own notes, be added by hand (no entry), and record
    -- how they were finished. A later entry that sounds like one is done only
    -- suggests it, and you confirm.
    ALTER TABLE todos ADD COLUMN notes TEXT;
    -- 1 once you've changed it, so re-filing the entry leaves it alone.
    ALTER TABLE todos ADD COLUMN edited INTEGER NOT NULL DEFAULT 0;
    -- 'you' when you deleted it (it shows in Trash), 'refile' when re-filing replaced it.
    ALTER TABLE todos ADD COLUMN deleted_by TEXT;
    -- done_source is "ticked" or "entry".
    ALTER TABLE todos ADD COLUMN done_source TEXT;
    ALTER TABLE todos ADD COLUMN suggested_done_entry TEXT;
    ALTER TABLE todos ADD COLUMN suggested_done_quote TEXT;

    -- Up to three questions per entry, asked once, after it's filed.
    CREATE TABLE followups (
        id           INTEGER PRIMARY KEY,
        entry_id     TEXT NOT NULL REFERENCES entries(id),
        idx          INTEGER NOT NULL,
        question     TEXT NOT NULL,
        about        TEXT,                 -- the words it's asking about
        start_s      REAL,
        answer       TEXT,
        status       TEXT NOT NULL DEFAULT 'open',   -- open | answered | skipped
        answered_at  TEXT,
        created_at   TEXT NOT NULL
    );
    CREATE INDEX followups_entry ON followups(entry_id, idx);

    CREATE TABLE rollups (
        id          INTEGER PRIMARY KEY,
        kind        TEXT NOT NULL,         -- daily | weekly | monthly | custom
        start_date  TEXT NOT NULL,
        end_date    TEXT NOT NULL,
        title       TEXT NOT NULL,
        content     TEXT NOT NULL,         -- JSON: short, by_topic, going_forward, mood
        entry_ids   TEXT NOT NULL,         -- JSON list
        model       TEXT,
        created_at  TEXT NOT NULL,
        deleted_at  TEXT
    );
    CREATE INDEX rollups_period ON rollups(kind, start_date);

    -- Set when an entry should be understood again (after edits or answers).
    -- Its current summary stays until the new one is ready.
    ALTER TABLE entries ADD COLUMN refile_requested_at TEXT;

    -- A merged topic is kept (hidden) so the merge can be undone.
    ALTER TABLE topics ADD COLUMN merged_into INTEGER REFERENCES topics(id);

    CREATE TABLE app_state (
        key    TEXT PRIMARY KEY,
        value  TEXT NOT NULL
    );
    """,
]

JSON_COLUMNS = {
    "waveform", "words", "corrections", "key_points", "people", "sounds_like", "payload",
    "content", "display", "entry_ids",
}


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def new_entry_id(when: datetime | None = None) -> str:
    when = (when or datetime.now()).astimezone()
    return f"{when:%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    out = dict(row)
    for key in JSON_COLUMNS & out.keys():
        if isinstance(out[key], str):
            out[key] = json.loads(out[key])
    return out


def to_json(value: Any) -> str | None:
    return None if value is None else json.dumps(value, ensure_ascii=False)


class Database:
    def __init__(self, path: Path):
        self.path = path
        self._write_lock = threading.RLock()
        self.migrate()

    def _open(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        return conn

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        conn = self._open()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        """A connection inside one transaction; commits on success."""
        with self._write_lock:
            conn = self._open()
            try:
                conn.execute("BEGIN IMMEDIATE")
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def migrate(self) -> None:
        with self._write_lock:
            conn = self._open()
            try:
                version = conn.execute("PRAGMA user_version").fetchone()[0]
                for number, sql in enumerate(MIGRATIONS[version:], start=version + 1):
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        for statement in _split_sql(sql):
                            conn.execute(statement)
                        conn.execute(f"PRAGMA user_version = {number}")
                        conn.execute("COMMIT")
                    except BaseException:
                        conn.execute("ROLLBACK")
                        raise
            finally:
                conn.close()

    # ---- small helpers -------------------------------------------------

    def one(self, sql: str, params: tuple | dict = ()) -> dict[str, Any] | None:
        with self.read() as conn:
            return row_to_dict(conn.execute(sql, params).fetchone())

    def all(self, sql: str, params: tuple | dict = ()) -> list[dict[str, Any]]:
        with self.read() as conn:
            return [row_to_dict(r) for r in conn.execute(sql, params).fetchall()]

    def update_entry(self, entry_id: str, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = now_iso()
        cols = ", ".join(f"{k} = :{k}" for k in fields)
        params = {k: (to_json(v) if k in JSON_COLUMNS else v) for k, v in fields.items()}
        params["_id"] = entry_id
        with self.write() as conn:
            conn.execute(f"UPDATE entries SET {cols} WHERE id = :_id", params)


def _split_sql(script: str) -> list[str]:
    """Split a migration into statements, keeping trigger bodies whole."""
    statements, buf = [], []
    for line in script.splitlines():
        buf.append(line)
        text = "\n".join(buf).strip()
        if not text.endswith(";"):
            continue
        if text.upper().startswith("CREATE TRIGGER") and not text.upper().endswith("END;"):
            continue
        if sqlite3.complete_statement(text):
            statements.append(text)
            buf = []
    rest = "\n".join(buf).strip()
    if rest:
        statements.append(rest)
    return statements
