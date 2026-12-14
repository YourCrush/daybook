"""Tidy up topics: Claude suggests merges, renames, moves, groups and archives.

Nothing is deleted. A merged topic is kept (hidden) with a pointer to the topic
it went into, and its name becomes an alternate name there. An archived topic is
only hidden. Every applied change is written to the operations log with exactly
what it changed, so it can be undone.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from . import prompts
from .db import Database, now_iso, to_json

STATE_KEY = "tidy_proposals"


class TidyError(ValueError):
    """A change that can't be applied (or undone) as things stand now."""


class TidyChange(BaseModel):
    action: Literal["merge", "rename", "move", "group", "archive"]
    topic_ids: list[int] = Field(description="The topics being changed (for merge: the ones merged away)")
    target_id: int | None = Field(description="merge: the topic they go into. move/group: the existing parent, or null")
    new_name: str | None = Field(description="rename: the new name. group: name for a new parent topic. Otherwise null")
    reason: str = Field(description="One short sentence, addressed to the person")
    sure: bool = Field(description="False when it's a judgment call they should look at")


class TidyOut(BaseModel):
    changes: list[TidyChange]


# ---- reviewing --------------------------------------------------------------------


def _topics(db: Database) -> dict[int, dict]:
    rows = db.all(
        """SELECT t.id, t.name, t.kind, t.description, t.parent_id, p.name AS parent,
                  (SELECT group_concat(alias, ', ') FROM topic_aliases a WHERE a.topic_id = t.id) AS aliases,
                  (SELECT count(*) FROM entry_topics et JOIN entries e ON e.id = et.entry_id
                   WHERE et.topic_id = t.id AND e.deleted_at IS NULL) AS entries,
                  (SELECT max(e.local_date) FROM entry_topics et JOIN entries e ON e.id = et.entry_id
                   WHERE et.topic_id = t.id AND e.deleted_at IS NULL) AS last_mentioned
           FROM topics t LEFT JOIN topics p ON p.id = t.parent_id
           WHERE t.deleted_at IS NULL AND t.archived_at IS NULL ORDER BY t.id"""
    )
    return {r["id"]: r for r in rows}


def _entries_of(db: Database, topic_ids: list[int]) -> int:
    if not topic_ids:
        return 0
    return db.one(
        f"""SELECT count(DISTINCT et.entry_id) AS n FROM entry_topics et JOIN entries e ON e.id = et.entry_id
            WHERE e.deleted_at IS NULL AND et.topic_id IN ({','.join('?' * len(topic_ids))})""",
        tuple(topic_ids),
    )["n"]


def _quote(names: list[str]) -> str:
    q = [f"“{n}”" for n in names]
    return q[0] if len(q) == 1 else f"{', '.join(q[:-1])} and {q[-1]}"


def describe(change: dict, topics: dict[int, dict]) -> str | None:
    """Plain-language description of a proposal, or None if it no longer makes sense."""
    ids = change["topic_ids"]
    if not ids or any(i not in topics for i in ids):
        return None
    names = [topics[i]["name"] for i in ids]
    target = topics.get(change.get("target_id") or -1)
    a = change["action"]
    if a == "merge":
        if not target or target["id"] in ids:
            return None
        return f"{_quote(names)} into {target['name']}"
    if a == "rename":
        new = " ".join((change.get("new_name") or "").split())
        if len(ids) != 1 or not new or new.lower() == names[0].lower():
            return None
        return f"{_quote(names)} to {new}"
    if a == "move":
        if len(ids) != 1:
            return None
        if target is None:
            return f"{_quote(names)} to the top level" if topics[ids[0]]["parent_id"] else None
        if target["id"] in descendants_of(topics, ids[0]):
            return None
        return f"{_quote(names)} under {target['name']}"
    if a == "group":
        parent = target["name"] if target else " ".join((change.get("new_name") or "").split())
        if not parent or (target and any(target["id"] in descendants_of(topics, i) for i in ids)):
            return None
        return f"{_quote(names)} under {parent}" + ("" if target else " (a new topic)")
    if a == "archive":
        return _quote(names)
    return None


def descendants_of(topics: dict[int, dict], topic_id: int) -> set[int]:
    out, frontier = {topic_id}, [topic_id]
    while frontier:
        cur = frontier.pop()
        for t in topics.values():
            if t["parent_id"] == cur and t["id"] not in out:
                out.add(t["id"])
                frontier.append(t["id"])
    return out


def review(db: Database, llm, model: str) -> dict:
    topics = _topics(db)
    lines = ["Topic index (id | name | kind | parent | aliases | entries | last mentioned | description):"]
    for t in topics.values():
        lines.append(
            f"{t['id']} | {t['name']} | {t['kind']} | {t['parent'] or '-'} | {t['aliases'] or '-'} | "
            f"{t['entries']} | {t['last_mentioned'] or 'never'} | {t['description'] or ''}"
        )
    lines.append(f"\nToday is {datetime.now():%Y-%m-%d}.")
    out = llm.structured(
        task="tidy_up",
        model=model,
        system=[{"type": "text", "text": prompts.TIDY_SYSTEM}],
        user="\n".join(lines),
        schema=TidyOut,
        effort="medium",
    )
    proposals = []
    for c in out.changes:
        change = c.model_dump()
        text = describe(change, topics)
        if text is None:
            continue
        ids = change["topic_ids"] + ([change["target_id"]] if change["action"] == "merge" else [])
        subtree = set()
        for i in change["topic_ids"]:
            subtree |= descendants_of(topics, i)
        affected = _entries_of(db, ids if change["action"] == "merge" else sorted(subtree))
        proposals.append(change | {"text": text, "entries": affected})
    saved = {"reviewed_at": now_iso(), "topic_count": len(topics), "proposals": proposals}
    _save(db, saved)
    return saved


def _save(db: Database, value: dict) -> None:
    with db.write() as conn:
        conn.execute(
            "INSERT INTO app_state(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (STATE_KEY, json.dumps(value)),
        )


def current(db: Database) -> dict:
    row = db.one("SELECT value FROM app_state WHERE key = ?", (STATE_KEY,))
    saved = json.loads(row["value"]) if row else {"reviewed_at": None, "topic_count": None, "proposals": []}
    # Drop proposals that no longer apply (topics merged, renamed or archived since).
    topics = _topics(db)
    saved["proposals"] = [p for p in saved["proposals"] if describe(p, topics) is not None]
    return saved


def history(db: Database, limit: int = 20) -> list[dict]:
    rows = db.all(
        "SELECT id, kind, payload, created_at, undone_at FROM operations WHERE kind LIKE 'tidy.%'"
        " ORDER BY id DESC LIMIT ?",
        (limit,),
    )
    return [
        {"id": r["id"], "kind": r["kind"], "summary": r["payload"]["summary"], "created_at": r["created_at"],
         "undone_at": r["undone_at"]}
        for r in rows
    ]


# ---- applying ------------------------------------------------------------------


def apply(db: Database, indexes: list[int]) -> list[dict]:
    """Apply the chosen proposals (by position). Each becomes one undoable operation."""
    saved = current(db)
    chosen = [saved["proposals"][i] for i in sorted(set(indexes)) if 0 <= i < len(saved["proposals"])]
    done, errors = [], []
    for p in chosen:
        try:
            done.append(_apply_one(db, p))
        except TidyError as e:
            errors.append(f"{p['text']}: {e}")
    applied = {json.dumps(p, sort_keys=True) for p in chosen}
    saved["proposals"] = [p for p in saved["proposals"] if json.dumps(p, sort_keys=True) not in applied]
    _save(db, saved)
    return done + [{"error": e} for e in errors]


def _apply_one(db: Database, p: dict) -> dict:
    topics = _topics(db)
    text = describe(p, topics)
    if text is None:
        raise TidyError("This no longer fits your topics.")
    now = now_iso()
    with db.write() as conn:
        action = p["action"]
        if action == "merge":
            payload = _merge(conn, p["topic_ids"], p["target_id"], now)
            verb = "Merged"
        elif action == "rename":
            payload = _rename(conn, p["topic_ids"][0], " ".join(p["new_name"].split()))
            verb = "Renamed"
        elif action == "move":
            payload = _move(conn, [p["topic_ids"][0]], p["target_id"])
            verb = "Moved"
        elif action == "group":
            parent = p["target_id"] or _make_parent(conn, " ".join(p["new_name"].split()), now)
            payload = _move(conn, p["topic_ids"], parent)
            payload["created_parent"] = None if p["target_id"] else parent
            verb = "Grouped"
        else:
            payload = {"topics": p["topic_ids"]}
            conn.execute(
                f"UPDATE topics SET archived_at = ? WHERE id IN ({','.join('?' * len(p['topic_ids']))})",
                (now, *p["topic_ids"]),
            )
            verb = "Archived"
        entries = p.get("entries", 0)
        payload["summary"] = f"{verb} {text}, {entries} {'entry' if entries == 1 else 'entries'}"
        cur = conn.execute(
            "INSERT INTO operations(kind, payload, created_at) VALUES (?, ?, ?)",
            (f"tidy.{action}", to_json(payload), now),
        )
        return {"id": cur.lastrowid, "summary": payload["summary"]}


def _rows(conn, sql: str, params: tuple) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def _merge(conn, sources: list[int], target: int, now: str) -> dict:
    out = {"target": target, "sources": []}
    tgt = conn.execute("SELECT parent_id FROM topics WHERE id = ?", (target,)).fetchone()
    if tgt["parent_id"] in sources:
        # The target was under one of the merged topics; lift it to that topic's parent.
        new_parent = conn.execute("SELECT parent_id FROM topics WHERE id = ?", (tgt["parent_id"],)).fetchone()["parent_id"]
        out["target_parent_before"] = tgt["parent_id"]
        conn.execute("UPDATE topics SET parent_id = ? WHERE id = ?", (new_parent, target))
    for s in sources:
        name = conn.execute("SELECT name FROM topics WHERE id = ?", (s,)).fetchone()["name"]
        rec: dict = {"id": s, "name": name}
        rec["entry_rows"] = _rows(conn, "SELECT * FROM entry_topics WHERE topic_id = ?", (s,))
        rec["moved_entries"] = []
        for row in rec["entry_rows"]:
            cur = conn.execute(
                "INSERT OR IGNORE INTO entry_topics(entry_id, topic_id, excerpt, start_s, end_s) VALUES (?, ?, ?, ?, ?)",
                (row["entry_id"], target, row["excerpt"], row["start_s"], row["end_s"]),
            )
            if cur.rowcount:
                rec["moved_entries"].append(row["entry_id"])
        conn.execute("DELETE FROM entry_topics WHERE topic_id = ?", (s,))

        rec["todo_ids"] = [r["id"] for r in _rows(conn, "SELECT id FROM todos WHERE topic_id = ?", (s,))]
        conn.execute("UPDATE todos SET topic_id = ? WHERE topic_id = ?", (target, s))
        rec["child_ids"] = [r["id"] for r in _rows(conn, "SELECT id FROM topics WHERE parent_id = ? AND id != ?", (s, target))]
        conn.execute("UPDATE topics SET parent_id = ? WHERE parent_id = ? AND id != ?", (target, s, target))
        rec["aliases"] = [r["alias"] for r in _rows(conn, "SELECT alias FROM topic_aliases WHERE topic_id = ?", (s,))]
        conn.execute("UPDATE topic_aliases SET topic_id = ? WHERE topic_id = ?", (target, s))
        cur = conn.execute("INSERT OR IGNORE INTO topic_aliases(topic_id, alias) VALUES (?, ?)", (target, name))
        rec["alias_added"] = bool(cur.rowcount)

        rec["links"] = _rows(conn, "SELECT * FROM topic_links WHERE a_id = ? OR b_id = ?", (s, s))
        rec["link_deltas"] = []
        for link in rec["links"]:
            other = link["b_id"] if link["a_id"] == s else link["a_id"]
            if other == target or other in sources:
                continue
            a, b = sorted((target, other))
            exists = conn.execute(
                "SELECT 1 FROM topic_links WHERE a_id = ? AND b_id = ? AND kind = ?", (a, b, link["kind"])
            ).fetchone()
            if exists:
                conn.execute(
                    "UPDATE topic_links SET weight = weight + ? WHERE a_id = ? AND b_id = ? AND kind = ?",
                    (link["weight"], a, b, link["kind"]),
                )
            else:
                conn.execute(
                    "INSERT INTO topic_links(a_id, b_id, kind, weight) VALUES (?, ?, ?, ?)", (a, b, link["kind"], link["weight"])
                )
            rec["link_deltas"].append({"a": a, "b": b, "kind": link["kind"], "weight": link["weight"], "created": not exists})
        conn.execute("DELETE FROM topic_links WHERE a_id = ? OR b_id = ?", (s, s))
        conn.execute("UPDATE topics SET merged_into = ?, archived_at = ?, updated_at = ? WHERE id = ?", (target, now, now, s))
        out["sources"].append(rec)
    return out


def _rename(conn, topic_id: int, new_name: str) -> dict:
    old = conn.execute("SELECT name FROM topics WHERE id = ?", (topic_id,)).fetchone()["name"]
    clash = conn.execute(
        "SELECT 1 FROM topics WHERE name = ? COLLATE NOCASE AND id != ? AND deleted_at IS NULL", (new_name, topic_id)
    ).fetchone() or conn.execute(
        "SELECT 1 FROM topic_aliases WHERE alias = ? AND topic_id != ?", (new_name, topic_id)
    ).fetchone()
    if clash:
        raise TidyError(f"Another topic is already called “{new_name}”.")
    removed = conn.execute("DELETE FROM topic_aliases WHERE alias = ? AND topic_id = ?", (new_name, topic_id)).rowcount
    added = conn.execute("INSERT OR IGNORE INTO topic_aliases(topic_id, alias) VALUES (?, ?)", (topic_id, old)).rowcount
    conn.execute("UPDATE topics SET name = ?, updated_at = ? WHERE id = ?", (new_name, now_iso(), topic_id))
    return {"topic": topic_id, "old_name": old, "new_name": new_name, "alias_added": bool(added), "alias_removed": bool(removed)}


def _move(conn, topic_ids: list[int], parent: int | None) -> dict:
    members = []
    for t in topic_ids:
        row = conn.execute("SELECT parent_id FROM topics WHERE id = ?", (t,)).fetchone()
        members.append({"id": t, "old_parent": row["parent_id"]})
        conn.execute("UPDATE topics SET parent_id = ?, updated_at = ? WHERE id = ?", (parent, now_iso(), t))
    return {"members": members, "parent": parent}


def _make_parent(conn, name: str, now: str) -> int:
    row = conn.execute(
        "SELECT id FROM topics WHERE name = ? COLLATE NOCASE AND deleted_at IS NULL AND merged_into IS NULL", (name,)
    ).fetchone()
    if row:
        conn.execute("UPDATE topics SET archived_at = NULL WHERE id = ?", (row["id"],))
        return row["id"]
    cur = conn.execute(
        "INSERT INTO topics(name, kind, created_at, updated_at) VALUES (?, 'topic', ?, ?)", (name, now, now)
    )
    return cur.lastrowid


# ---- undoing ----------------------------------------------------------------------


def undo(db: Database, operation_id: int) -> dict:
    op = db.one("SELECT * FROM operations WHERE id = ?", (operation_id,))
    if op is None or not op["kind"].startswith("tidy."):
        raise TidyError("There's nothing to undo there.")
    if op["undone_at"]:
        raise TidyError("That change was already undone.")
    p, action = op["payload"], op["kind"].split(".", 1)[1]
    with db.write() as conn:
        if action == "merge":
            _undo_merge(conn, p)
        elif action == "rename":
            clash = conn.execute(
                "SELECT 1 FROM topics WHERE name = ? COLLATE NOCASE AND id != ? AND deleted_at IS NULL",
                (p["old_name"], p["topic"]),
            ).fetchone()
            if clash:
                raise TidyError(f"Another topic is called “{p['old_name']}” now, so the old name can't come back.")
            if p["alias_added"]:
                conn.execute("DELETE FROM topic_aliases WHERE alias = ? AND topic_id = ?", (p["old_name"], p["topic"]))
            conn.execute("UPDATE topics SET name = ? WHERE id = ?", (p["old_name"], p["topic"]))
            if p["alias_removed"]:
                conn.execute("INSERT OR IGNORE INTO topic_aliases(topic_id, alias) VALUES (?, ?)", (p["topic"], p["new_name"]))
        elif action in ("move", "group"):
            for m in p["members"]:
                conn.execute("UPDATE topics SET parent_id = ? WHERE id = ? AND parent_id IS ?", (m["old_parent"], m["id"], p["parent"]))
            made = p.get("created_parent")
            if made:
                busy = conn.execute(
                    "SELECT (SELECT count(*) FROM entry_topics WHERE topic_id = :t) + (SELECT count(*) FROM topics WHERE parent_id = :t) AS n",
                    {"t": made},
                ).fetchone()["n"]
                if not busy:  # the topic Tidy up made is empty again; hide it
                    conn.execute("UPDATE topics SET archived_at = ? WHERE id = ?", (now_iso(), made))
        elif action == "archive":
            conn.execute(
                f"UPDATE topics SET archived_at = NULL WHERE id IN ({','.join('?' * len(p['topics']))})", tuple(p["topics"])
            )
        conn.execute("UPDATE operations SET undone_at = ? WHERE id = ?", (now_iso(), operation_id))
    return {"id": operation_id, "summary": p["summary"]}


def _undo_merge(conn, p: dict) -> None:
    target = p["target"]
    for rec in reversed(p["sources"]):
        s = rec["id"]
        conn.execute("UPDATE topics SET merged_into = NULL, archived_at = NULL WHERE id = ?", (s,))
        for d in rec["link_deltas"]:
            if d["created"]:
                conn.execute("DELETE FROM topic_links WHERE a_id = ? AND b_id = ? AND kind = ?", (d["a"], d["b"], d["kind"]))
            else:
                conn.execute(
                    "UPDATE topic_links SET weight = weight - ? WHERE a_id = ? AND b_id = ? AND kind = ?",
                    (d["weight"], d["a"], d["b"], d["kind"]),
                )
        for link in rec["links"]:
            conn.execute(
                "INSERT OR REPLACE INTO topic_links(a_id, b_id, kind, weight) VALUES (?, ?, ?, ?)",
                (link["a_id"], link["b_id"], link["kind"], link["weight"]),
            )
        if rec["alias_added"]:
            conn.execute("DELETE FROM topic_aliases WHERE alias = ? AND topic_id = ?", (rec["name"], target))
        for alias in rec["aliases"]:
            conn.execute("UPDATE topic_aliases SET topic_id = ? WHERE alias = ? AND topic_id = ?", (s, alias, target))
        for c in rec["child_ids"]:
            conn.execute("UPDATE topics SET parent_id = ? WHERE id = ? AND parent_id = ?", (s, c, target))
        for t in rec["todo_ids"]:
            conn.execute("UPDATE todos SET topic_id = ? WHERE id = ? AND topic_id = ?", (s, t, target))
        for entry_id in rec["moved_entries"]:
            conn.execute("DELETE FROM entry_topics WHERE entry_id = ? AND topic_id = ?", (entry_id, target))
        for row in rec["entry_rows"]:
            conn.execute(
                "INSERT OR IGNORE INTO entry_topics(entry_id, topic_id, excerpt, start_s, end_s) VALUES (?, ?, ?, ?, ?)",
                (row["entry_id"], s, row["excerpt"], row["start_s"], row["end_s"]),
            )
    if "target_parent_before" in p:
        conn.execute("UPDATE topics SET parent_id = ? WHERE id = ?", (p["target_parent_before"], target))
