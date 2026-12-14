"""Topics: the tree, the graph, a topic's page, edits, and its running summary."""

from __future__ import annotations

from datetime import date, timedelta

from pydantic import BaseModel, Field

from . import prompts
from .db import Database, now_iso
from .mirror import Mirror


class TopicError(ValueError):
    """An edit that can't be made, with a message for the user."""


def _since(days: int | None) -> str | None:
    return (date.today() - timedelta(days=days)).isoformat() if days else None


def _subtrees(topics: list[dict]) -> dict[int, set[int]]:
    """Each topic's id plus the ids of everything filed beneath it."""
    children: dict[int, list[int]] = {}
    for t in topics:
        if t["parent_id"] is not None:
            children.setdefault(t["parent_id"], []).append(t["id"])
    out: dict[int, set[int]] = {}
    for t in topics:
        seen, stack = {t["id"]}, [t["id"]]
        while stack:
            for c in children.get(stack.pop(), []):
                if c not in seen:
                    seen.add(c)
                    stack.append(c)
        out[t["id"]] = seen
    return out


def list_topics(db: Database, days: int | None = None) -> list[dict]:
    """Every live topic with mention counts (all time, and within the window if given).

    A topic's counts include entries filed under its sub-topics: "Health" covers
    the gym and the dentist even when no entry names Health itself.
    """
    since = _since(days)
    topics = db.all(
        """SELECT t.id, t.name, t.kind, t.description, t.parent_id, p.name AS parent
           FROM topics t LEFT JOIN topics p ON p.id = t.parent_id
           WHERE t.deleted_at IS NULL AND t.archived_at IS NULL
           ORDER BY t.name COLLATE NOCASE"""
    )
    by_topic: dict[int, list[dict]] = {}
    for m in db.all(
        """SELECT et.topic_id, e.id, e.local_date, e.recorded_at
           FROM entry_topics et JOIN entries e ON e.id = et.entry_id WHERE e.deleted_at IS NULL"""
    ):
        by_topic.setdefault(m["topic_id"], []).append(m)
    subtrees = _subtrees(topics)
    for t in topics:
        entries = {m["id"]: m for tid in subtrees[t["id"]] for m in by_topic.get(tid, [])}
        t["entry_count"] = len(entries)
        t["recent_count"] = sum(1 for m in entries.values() if not since or m["local_date"] >= since)
        t["last_mentioned"] = max((m["recorded_at"] for m in entries.values()), default=None)
    return topics


def graph(db: Database, days: int | None = None) -> dict:
    """Topics mentioned in the window (plus their parents), with both kinds of link."""
    topics = {t["id"]: t for t in list_topics(db, days)}
    keep = {tid for tid, t in topics.items() if t["recent_count"] > 0}
    # Parents stay so every topic shows where it belongs.
    for tid in list(keep):
        parent = topics[tid]["parent_id"]
        while parent and parent in topics and parent not in keep:
            keep.add(parent)
            parent = topics[parent]["parent_id"]
    edges = [
        {"source": t["parent_id"], "target": tid, "kind": "parent", "weight": 1}
        for tid, t in topics.items()
        if tid in keep and t["parent_id"] in keep
    ]
    for link in db.all("SELECT a_id, b_id, kind, weight FROM topic_links"):
        if link["a_id"] in keep and link["b_id"] in keep:
            edges.append(
                {"source": link["a_id"], "target": link["b_id"], "kind": link["kind"], "weight": link["weight"]}
            )
    entries = db.one(
        "SELECT count(*) AS n, min(local_date) AS first FROM entries"
        " WHERE deleted_at IS NULL AND title IS NOT NULL" + (" AND local_date >= ?" if days else ""),
        (_since(days),) if days else (),
    )
    return {
        "nodes": [topics[tid] for tid in sorted(keep)],
        "edges": edges,
        "entry_count": entries["n"],
        "first_date": entries["first"],
    }


def ancestors(db: Database, topic_id: int) -> list[dict]:
    chain, seen = [], {topic_id}
    row = db.one("SELECT parent_id FROM topics WHERE id = ?", (topic_id,))
    parent = row["parent_id"] if row else None
    while parent and parent not in seen:
        seen.add(parent)
        p = db.one("SELECT id, name, parent_id FROM topics WHERE id = ? AND deleted_at IS NULL", (parent,))
        if not p:
            break
        chain.insert(0, {"id": p["id"], "name": p["name"]})
        parent = p["parent_id"]
    return chain


def descendants(db: Database, topic_id: int) -> set[int]:
    rows = db.all(
        "WITH RECURSIVE sub(id) AS (SELECT ? UNION SELECT t.id FROM topics t JOIN sub ON t.parent_id = sub.id)"
        " SELECT id FROM sub",
        (topic_id,),
    )
    return {r["id"] for r in rows}


def detail(db: Database, topic_id: int, mention_limit: int = 50) -> dict | None:
    t = db.one(
        "SELECT id, name, kind, description, parent_id, summary, summary_mentions, created_at"
        " FROM topics WHERE id = ? AND deleted_at IS NULL",
        (topic_id,),
    )
    if t is None:
        return None
    everything = list_topics(db)
    subtree = _subtrees(everything).get(topic_id, {topic_id})
    names = {x["id"]: x["name"] for x in everything}
    marks = ",".join("?" * len(subtree))
    mentions: list[dict] = []
    seen: set[str] = set()
    # Direct mentions first, so an entry that names both this topic and a
    # sub-topic shows its own excerpt for this one.
    for m in db.all(
        f"""SELECT e.id AS entry_id, e.title, e.recorded_at, e.mood_valence, e.mood_label,
                   et.excerpt, et.start_s, et.topic_id
            FROM entry_topics et JOIN entries e ON e.id = et.entry_id
            WHERE et.topic_id IN ({marks}) AND e.deleted_at IS NULL
            ORDER BY e.recorded_at DESC, et.topic_id != ?""",
        (*subtree, topic_id),
    ):
        if m["entry_id"] in seen:
            continue
        seen.add(m["entry_id"])
        tid = m.pop("topic_id")
        mentions.append(m | {"via": names.get(tid) if tid != topic_id else None})
    children = sorted(
        (
            {"id": x["id"], "name": x["name"], "kind": x["kind"], "entry_count": x["entry_count"]}
            for x in everything
            if x["parent_id"] == topic_id
        ),
        key=lambda c: (-c["entry_count"], c["name"]),
    )
    related = db.all(
        """SELECT t.id, t.name, t.kind, l.weight
           FROM topic_links l JOIN topics t ON t.id = CASE WHEN l.a_id = :id THEN l.b_id ELSE l.a_id END
           WHERE (l.a_id = :id OR l.b_id = :id) AND t.deleted_at IS NULL AND t.archived_at IS NULL
             AND t.id != coalesce((SELECT parent_id FROM topics WHERE id = :id), -1)
           ORDER BY l.weight DESC, t.name LIMIT 8""",
        {"id": topic_id},
    )
    aliases = [r["alias"] for r in db.all("SELECT alias FROM topic_aliases WHERE topic_id = ? ORDER BY alias", (topic_id,))]
    count = len(mentions)
    return t | {
        "breadcrumb": ancestors(db, topic_id),
        "children": children,
        "related": related,
        "aliases": aliases,
        "entry_count": count,
        "first_mentioned": mentions[-1]["recorded_at"] if mentions else None,
        "last_mentioned": mentions[0]["recorded_at"] if mentions else None,
        "mentions": mentions[:mention_limit],
        # A summary is worth writing once there's more than one mention to combine.
        "summary_stale": count >= 2 and (t["summary_mentions"] or 0) != count,
    }


def update(
    db: Database,
    mirror: Mirror,
    topic_id: int,
    *,
    name: str | None = None,
    parent_id: int | None | str = "unchanged",
    description: str | None = None,
    kind: str | None = None,
) -> dict:
    t = db.one("SELECT * FROM topics WHERE id = ? AND deleted_at IS NULL", (topic_id,))
    if t is None:
        raise TopicError("That topic no longer exists.")
    affected_topics = {topic_id}
    fields: dict = {}

    if name is not None:
        name = " ".join(name.split())
        if not name:
            raise TopicError("Give the topic a name.")
        clash = db.one(
            "SELECT id FROM topics WHERE name = ? COLLATE NOCASE AND id != ? AND deleted_at IS NULL",
            (name, topic_id),
        ) or db.one("SELECT topic_id AS id FROM topic_aliases WHERE alias = ? AND topic_id != ?", (name, topic_id))
        if clash:
            raise TopicError(f"Another topic is already called “{name}”. Merging topics comes with Tidy up.")
        if name != t["name"]:
            fields["name"] = name

    if parent_id != "unchanged":
        if parent_id is not None:
            if parent_id in descendants(db, topic_id):
                raise TopicError("A topic can't go under itself or one of its own sub-topics.")
            if not db.one("SELECT id FROM topics WHERE id = ? AND deleted_at IS NULL", (parent_id,)):
                raise TopicError("That parent topic no longer exists.")
        if parent_id != t["parent_id"]:
            fields["parent_id"] = parent_id
            affected_topics |= {p for p in (t["parent_id"], parent_id) if p}

    if description is not None:
        fields["description"] = description.strip() or None
    if kind is not None:
        if kind not in ("topic", "person", "place", "project"):
            raise TopicError("Unknown kind of topic.")
        fields["kind"] = kind

    if fields:
        with db.write() as conn:
            if "name" in fields:
                # The old name keeps working: future mentions of it still land here.
                conn.execute("DELETE FROM topic_aliases WHERE alias = ? AND topic_id = ?", (fields["name"], topic_id))
                conn.execute(
                    "INSERT OR IGNORE INTO topic_aliases(topic_id, alias) VALUES (?, ?)", (topic_id, t["name"])
                )
            sets = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(
                f"UPDATE topics SET {sets}, updated_at = ? WHERE id = ?",
                (*fields.values(), now_iso(), topic_id),
            )
        # Notes that link to this topic by name need rewriting after a rename.
        if "name" in fields:
            affected_topics |= {r["id"] for r in db.all("SELECT id FROM topics WHERE parent_id = ?", (topic_id,))}
            for row in db.all("SELECT entry_id FROM entry_topics WHERE topic_id = ?", (topic_id,)):
                mirror.write_entry(row["entry_id"])
        for tid in affected_topics:
            mirror.write_topic(tid)
    return detail(db, topic_id)


class TopicSummary(BaseModel):
    summary: str = Field(description="2 to 5 sentences")


def summarize(db: Database, llm, *, model: str, topic_id: int) -> dict:
    """Write the topic's running summary from its mentions (most recent 40)."""
    t = detail(db, topic_id, mention_limit=40)
    if t is None:
        raise TopicError("That topic no longer exists.")
    lines = [
        f"Topic: {t['name']} ({t['kind']})",
        f"Part of: {' / '.join(a['name'] for a in t['breadcrumb']) or '-'}",
        f"Description: {t['description'] or '-'}",
        f"Also called: {', '.join(t['aliases']) or '-'}",
        f"Previous summary: {t['summary'] or '(none yet)'}",
        "",
        f"Mentions, newest first ({t['entry_count']} in total):",
    ]
    for m in t["mentions"]:
        summary = db.one("SELECT summary FROM entries WHERE id = ?", (m["entry_id"],))["summary"]
        lines.append(
            f"- {m['recorded_at'][:10]} | {m['title'] or 'Untitled'} | "
            + (f"under sub-topic {m['via']} | " if m["via"] else "")
            + f"excerpt: “{m['excerpt'] or ''}” | entry summary: {summary or ''}"
        )
    result = llm.structured(
        task="topic_summary",
        model=model,
        system=[{"type": "text", "text": prompts.TOPIC_SUMMARY_SYSTEM}],
        user="\n".join(lines),
        schema=TopicSummary,
        effort="low",
        max_tokens=8000,
    )
    with db.write() as conn:
        conn.execute(
            "UPDATE topics SET summary = ?, summary_mentions = ?, updated_at = ? WHERE id = ?",
            (result.summary.strip(), t["entry_count"], now_iso(), topic_id),
        )
    return detail(db, topic_id)
