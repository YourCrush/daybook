"""To-dos: listing, editing, adding by hand, and confirming ones that sound done."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from .db import Database, now_iso

FIELDS = """t.id, t.text, t.notes, t.due_date, t.topic_id, tp.name AS topic, t.entry_id,
            e.recorded_at, e.title AS entry_title, t.created_at, t.done_at, t.done_source,
            t.suggested_done_entry, t.suggested_done_quote, se.recorded_at AS suggested_done_at,
            se.title AS suggested_done_title"""

JOINS = """FROM todos t
           LEFT JOIN entries e ON e.id = t.entry_id
           LEFT JOIN topics tp ON tp.id = t.topic_id
           LEFT JOIN entries se ON se.id = t.suggested_done_entry AND se.deleted_at IS NULL"""

# A to-do is live unless it was deleted, or the entry it came from is in Trash.
LIVE = "t.deleted_at IS NULL AND (t.entry_id IS NULL OR e.deleted_at IS NULL)"


class TodoError(ValueError):
    """An edit that can't be made, with a message for the user."""


def get(db: Database, todo_id: int) -> dict | None:
    return db.one(f"SELECT {FIELDS} {JOINS} WHERE t.id = ?", (todo_id,))


def open_todos(db: Database, limit: int | None = None) -> list[dict]:
    sql = (
        f"SELECT {FIELDS} {JOINS} WHERE t.done_at IS NULL AND {LIVE}"
        " ORDER BY t.due_date IS NULL, t.due_date, coalesce(e.recorded_at, t.created_at) DESC"
    )
    if limit:
        sql += f" LIMIT {int(limit)}"
    return db.all(sql)


def overview(db: Database, done_days: int = 7) -> dict:
    since = (datetime.now().astimezone() - timedelta(days=done_days)).isoformat(timespec="seconds")
    done = db.all(
        f"SELECT {FIELDS} {JOINS} WHERE t.done_at >= ? AND {LIVE} ORDER BY t.done_at DESC", (since,)
    )
    return {"open": open_todos(db), "done": done, "today": date.today().isoformat()}


def _valid_date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as e:
        raise TodoError("Use a date like 2026-12-18.") from e


def _check_topic(db: Database, topic_id: int | None) -> int | None:
    if topic_id is None:
        return None
    if not db.one("SELECT 1 FROM topics WHERE id = ? AND deleted_at IS NULL", (topic_id,)):
        raise TodoError("That topic no longer exists.")
    return topic_id


def create(db: Database, *, text: str, notes: str | None = None, due_date: str | None = None,
           topic_id: int | None = None) -> dict:
    text = text.strip()
    if not text:
        raise TodoError("Write what needs doing.")
    with db.write() as conn:
        cur = conn.execute(
            "INSERT INTO todos(entry_id, text, notes, due_date, topic_id, created_at) VALUES (NULL, ?, ?, ?, ?, ?)",
            (text, (notes or "").strip() or None, _valid_date(due_date), _check_topic(db, topic_id), now_iso()),
        )
        todo_id = cur.lastrowid
    return get(db, todo_id)


def update(db: Database, todo_id: int, changes: dict) -> dict:
    """Apply only the fields present in `changes` (done, text, notes, due_date, topic_id)."""
    row = db.one("SELECT * FROM todos WHERE id = ? AND deleted_at IS NULL", (todo_id,))
    if row is None:
        raise TodoError("That to-do no longer exists.")
    sets: dict = {}
    if "text" in changes:
        text = (changes["text"] or "").strip()
        if not text:
            raise TodoError("A to-do needs some text.")
        sets["text"] = text
    if "notes" in changes:
        sets["notes"] = (changes["notes"] or "").strip() or None
    if "due_date" in changes:
        sets["due_date"] = _valid_date(changes["due_date"])
    if "topic_id" in changes:
        sets["topic_id"] = _check_topic(db, changes["topic_id"])
    if "done" in changes and changes["done"] is not None:
        if changes["done"]:
            if not row["done_at"]:
                sets.update(done_at=now_iso(), done_source=changes.get("done_source") or "ticked")
        else:
            sets.update(done_at=None, done_source=None)
        # Answering the question settles any "sounds done" suggestion.
        sets.update(suggested_done_entry=None, suggested_done_quote=None)
    if sets.keys() & {"text", "notes", "due_date", "topic_id"}:
        sets["edited"] = 1
    if sets:
        cols = ", ".join(f"{k} = :{k}" for k in sets)
        with db.write() as conn:
            conn.execute(f"UPDATE todos SET {cols} WHERE id = :_id", sets | {"_id": todo_id})
    return get(db, todo_id)


def resolve_suggestion(db: Database, todo_id: int, accept: bool) -> dict:
    """You confirmed (or turned down) that a later entry finished this to-do."""
    row = db.one("SELECT suggested_done_entry FROM todos WHERE id = ?", (todo_id,))
    if row is None:
        raise TodoError("That to-do no longer exists.")
    if accept:
        return update(db, todo_id, {"done": True, "done_source": "entry"})
    with db.write() as conn:
        conn.execute(
            "UPDATE todos SET suggested_done_entry = NULL, suggested_done_quote = NULL WHERE id = ?", (todo_id,)
        )
    return get(db, todo_id)


def suggest_done(db: Database, entry_id: str, todo_id: int, quote: str) -> bool:
    """Record that `entry_id` sounds like it finished an open to-do. Never ticks it."""
    with db.write() as conn:
        cur = conn.execute(
            """UPDATE todos SET suggested_done_entry = ?, suggested_done_quote = ?
               WHERE id = ? AND done_at IS NULL AND deleted_at IS NULL
                 AND coalesce(entry_id, '') != ?""",
            (entry_id, quote.strip()[:300], todo_id, entry_id),
        )
        return cur.rowcount > 0


def delete(db: Database, todo_id: int) -> None:
    with db.write() as conn:
        conn.execute("UPDATE todos SET deleted_at = ?, deleted_by = 'you' WHERE id = ?", (now_iso(), todo_id))


def restore(db: Database, todo_id: int) -> dict | None:
    with db.write() as conn:
        conn.execute("UPDATE todos SET deleted_at = NULL, deleted_by = NULL WHERE id = ?", (todo_id,))
    return get(db, todo_id)
