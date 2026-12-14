"""Trash: entries, chats, to-dos and rollups you deleted, until you empty it.

Moving something to Trash only hides it. Deleting from Trash is the one place
Daybook removes your content for good, and only after you confirm.
"""

from __future__ import annotations

import logging

from .config import Paths
from .db import Database

log = logging.getLogger(__name__)

KINDS = ("entry", "chat", "todo", "rollup")


def contents(db: Database) -> dict:
    return {
        "entries": db.all(
            "SELECT id, title, recorded_at, duration_s, deleted_at, source FROM entries"
            " WHERE deleted_at IS NOT NULL ORDER BY deleted_at DESC"
        ),
        "chats": db.all("SELECT id, title, created_at, deleted_at FROM chats WHERE deleted_at IS NOT NULL ORDER BY deleted_at DESC"),
        "todos": db.all(
            "SELECT id, text, entry_id, deleted_at FROM todos WHERE deleted_at IS NOT NULL AND deleted_by = 'you'"
            " ORDER BY deleted_at DESC"
        ),
        "rollups": db.all(
            "SELECT id, kind, title, created_at, deleted_at FROM rollups WHERE deleted_at IS NOT NULL ORDER BY deleted_at DESC"
        ),
    }


def restore(db: Database, kind: str, item_id) -> None:
    table = {"entry": "entries", "chat": "chats", "todo": "todos", "rollup": "rollups"}[kind]
    extra = ", deleted_by = NULL" if kind == "todo" else ""
    with db.write() as conn:
        conn.execute(f"UPDATE {table} SET deleted_at = NULL{extra} WHERE id = ?", (item_id,))


def delete_forever(db: Database, paths: Paths, items: list[tuple[str, object]]) -> int:
    """Permanently delete items that are in Trash. Anything not in Trash is left alone."""
    removed = 0
    files = []
    with db.write() as conn:
        for kind, item_id in items:
            if kind == "entry":
                row = conn.execute(
                    "SELECT audio_path, audio_deleted_at FROM entries WHERE id = ? AND deleted_at IS NOT NULL", (item_id,)
                ).fetchone()
                if row is None:
                    continue
                target = paths.audio_file(row["audio_path"])
                if target is not None and not row["audio_deleted_at"]:
                    files.append(target)
                for sql in (
                    "DELETE FROM entry_segments WHERE entry_id = ?",
                    "DELETE FROM entry_topics WHERE entry_id = ?",
                    "DELETE FROM chunks WHERE entry_id = ?",
                    "DELETE FROM followups WHERE entry_id = ?",
                    "DELETE FROM todos WHERE entry_id = ?",
                    "UPDATE todos SET suggested_done_entry = NULL, suggested_done_quote = NULL WHERE suggested_done_entry = ?",
                    "UPDATE topics SET created_by_entry = NULL WHERE created_by_entry = ?",
                    "UPDATE llm_calls SET entry_id = NULL WHERE entry_id = ?",
                    "DELETE FROM entries WHERE id = ?",
                ):
                    conn.execute(sql, (item_id,))
            elif kind == "chat":
                if conn.execute("SELECT 1 FROM chats WHERE id = ? AND deleted_at IS NOT NULL", (item_id,)).fetchone() is None:
                    continue
                conn.execute("DELETE FROM chat_messages WHERE chat_id = ?", (item_id,))
                conn.execute("DELETE FROM chats WHERE id = ?", (item_id,))
            elif kind == "todo":
                if not conn.execute("DELETE FROM todos WHERE id = ? AND deleted_by = 'you'", (item_id,)).rowcount:
                    continue
            elif kind == "rollup":
                if not conn.execute("DELETE FROM rollups WHERE id = ? AND deleted_at IS NOT NULL", (item_id,)).rowcount:
                    continue
            else:
                continue
            removed += 1
    for f in files:
        try:
            f.unlink(missing_ok=True)
        except OSError:
            log.exception("Couldn't remove %s", f)
    log.info("Deleted %d items from Trash for good", removed)
    return removed


def everything(db: Database) -> list[tuple[str, object]]:
    c = contents(db)
    return (
        [("entry", e["id"]) for e in c["entries"]]
        + [("chat", x["id"]) for x in c["chats"]]
        + [("todo", x["id"]) for x in c["todos"]]
        + [("rollup", x["id"]) for x in c["rollups"]]
    )
