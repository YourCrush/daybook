"""The language steps of the pipeline: vocabulary correction, understanding, filing.

Each step takes plain data and an ``LLM``-like object, so tests can pass a fake.
"""

from __future__ import annotations

import re
from datetime import datetime
from difflib import SequenceMatcher
from typing import Literal

from pydantic import BaseModel, Field

from . import prompts
from .db import Database, now_iso, to_json

# ---- schemas ----------------------------------------------------------------


class Correction(BaseModel):
    heard: str = Field(description="Exact text from the transcript")
    corrected: str = Field(description="The vocabulary term it should be")
    reason: str


class CorrectionResult(BaseModel):
    corrections: list[Correction]


class Mood(BaseModel):
    valence: Literal[-2, -1, 0, 1, 2]
    label: str


class TodoOut(BaseModel):
    text: str
    due_date: str | None = Field(description="YYYY-MM-DD, or null")
    topic: str | None = Field(description="Name of a topic from the topics list, or null")


class TopicOut(BaseModel):
    name: str
    kind: Literal["topic", "person", "place", "project"]
    existing_topic_id: int | None = Field(description="Id from the topic index, or null if new")
    parent: str | None = Field(description="Name of the parent topic, or null")
    description: str
    excerpt: str = Field(description="Short phrase copied from the transcript")


class FollowupOut(BaseModel):
    question: str
    about: str = Field(description="Short phrase copied from the transcript that the question is about")


class FinishedTodoOut(BaseModel):
    todo_id: int = Field(description="Id from the list of open to-dos")
    quote: str = Field(description="The words from the transcript that say it's done")


class Understanding(BaseModel):
    title: str
    summary: str
    key_points: list[str]
    mood: Mood
    todos: list[TodoOut]
    topics: list[TopicOut]
    people: list[str]
    followups: list[FollowupOut] = Field(default_factory=list)
    finished_todos: list[FinishedTodoOut] = Field(default_factory=list)


MAX_FOLLOWUPS = 3


# ---- vocabulary correction ---------------------------------------------------


def vocabulary_terms(db: Database) -> list[dict]:
    """The user's vocabulary plus the names of known people, places and projects."""
    vocab = db.all("SELECT term, sounds_like, note FROM vocabulary ORDER BY term COLLATE NOCASE")
    known = {v["term"].lower() for v in vocab}
    for t in db.all(
        "SELECT name, kind FROM topics WHERE deleted_at IS NULL AND kind IN ('person','place','project')"
        " ORDER BY name COLLATE NOCASE"
    ):
        if t["name"].lower() not in known:
            vocab.append({"term": t["name"], "sounds_like": [], "note": t["kind"]})
    return vocab


def format_vocabulary(vocab: list[dict]) -> str:
    lines = []
    for v in vocab:
        line = f"- {v['term']}"
        if v.get("note"):
            line += f" ({v['note']})"
        if v.get("sounds_like"):
            line += f"; sounds like: {', '.join(v['sounds_like'])}"
        lines.append(line)
    return "\n".join(lines)


def correct_transcript(llm, *, model: str, transcript: str, vocab: list[dict], entry_id: str):
    if not vocab or not transcript.strip():
        return []
    system = [
        {"type": "text", "text": prompts.CORRECTION_SYSTEM},
        {
            "type": "text",
            "text": "Vocabulary:\n" + format_vocabulary(vocab),
            "cache_control": {"type": "ephemeral"},
        },
    ]
    result = llm.structured(
        task="correction",
        model=model,
        system=system,
        user=f"Transcript:\n<transcript>\n{transcript}\n</transcript>",
        schema=CorrectionResult,
        effort="low",
        max_tokens=8_000,
        entry_id=entry_id,
    )
    return [c for c in result.corrections if c.heard.strip() and c.heard != c.corrected]


def apply_corrections(text: str, corrections: list[Correction]) -> tuple[str, list[dict]]:
    """Replace each heard phrase (whole words only). Returns text and the applied list."""
    applied = []
    for c in corrections:
        pattern = re.compile(r"(?<!\w)" + re.escape(c.heard) + r"(?!\w)")
        text, n = pattern.subn(c.corrected, text)
        if n:
            applied.append({"heard": c.heard, "corrected": c.corrected, "reason": c.reason})
    return text, applied


# ---- understanding -------------------------------------------------------------


def topic_index(db: Database) -> list[dict]:
    return db.all(
        """
        SELECT t.id, t.name, t.kind, t.description, p.name AS parent,
               (SELECT group_concat(alias, ', ') FROM topic_aliases a WHERE a.topic_id = t.id) AS aliases,
               (SELECT count(*) FROM entry_topics et WHERE et.topic_id = t.id) AS entries
        FROM topics t LEFT JOIN topics p ON p.id = t.parent_id
        WHERE t.deleted_at IS NULL AND t.archived_at IS NULL
        ORDER BY t.id
        """
    )


def format_topic_index(topics: list[dict]) -> str:
    if not topics:
        return "Existing topic index: (empty; this is one of the first entries)"
    lines = ["Existing topic index (id | name | kind | parent | aliases | entries | description):"]
    for t in topics:
        lines.append(
            f"{t['id']} | {t['name']} | {t['kind']} | {t['parent'] or '-'} | "
            f"{t['aliases'] or '-'} | {t['entries']} | {t['description'] or ''}"
        )
    return "\n".join(lines)


def format_open_todos(todos: list[dict]) -> str:
    if not todos:
        return "Open to-dos from earlier entries: (none)"
    lines = ["Open to-dos from earlier entries (id | to-do | due):"]
    for t in todos:
        lines.append(f"{t['id']} | {t['text']} | {t['due_date'] or '-'}")
    return "\n".join(lines)


def format_answers(answers: list[dict]) -> str:
    lines = ["After recording, the speaker answered these follow-up questions. Treat the answers as part of the entry:"]
    for a in answers:
        lines.append(f"Q: {a['question']}\nA: {a['answer']}")
    return "\n\n".join(lines)


def understand(
    llm, *, model: str, transcript: str, recorded_at: datetime, topics: list[dict],
    strictness: int, entry_id: str, ask_followups: bool = False,
    open_todos: list[dict] | None = None, answers: list[dict] | None = None,
) -> Understanding:
    system = [
        {
            "type": "text",
            "text": prompts.UNDERSTANDING_SYSTEM.format(
                strictness=prompts.strictness_text(strictness)
            ),
        },
        {
            "type": "text",
            "text": format_topic_index(topics),
            "cache_control": {"type": "ephemeral"},
        },
    ]
    parts = [
        f"Recorded {recorded_at:%A, %B %d, %Y at %I:%M %p} (date: {recorded_at:%Y-%m-%d}).",
        format_open_todos(open_todos or []),
        "Follow-up questions: ask up to 3 if they're worth it."
        if ask_followups
        else "Follow-up questions: don't ask any this time (return an empty list).",
        f"<transcript>\n{transcript}\n</transcript>",
    ]
    if answers:
        parts.append(format_answers(answers))
    user = "\n\n".join(parts)
    result = llm.structured(
        task="understanding",
        model=model,
        system=system,
        user=user,
        schema=Understanding,
        effort="medium",
        entry_id=entry_id,
    )
    if getattr(llm, "is_local", False):
        drop_mismatched_ids(result.topics, topics)
    if not ask_followups:
        result.followups = []
    result.followups = [f for f in result.followups if f.question.strip()][:MAX_FOLLOWUPS]
    known = {t["id"] for t in open_todos or []}
    result.finished_todos = [f for f in result.finished_todos if f.todo_id in known]
    return result


def drop_mismatched_ids(found: list[TopicOut], index: list[dict]) -> None:
    """Small models sometimes give a topic the id of an unrelated one, which would
    file the entry in the wrong place. Keep an id only if the names have a word in
    common; without it, the topic is matched by its exact name or created."""
    by_id = {t["id"]: t for t in index}
    for t in found:
        known = by_id.get(t.existing_topic_id)
        if known is None:
            t.existing_topic_id = None
            continue
        words = set(_norm(f"{known['name']} {known['aliases'] or ''}").split())
        if not words & set(_norm(t.name).split()):
            t.existing_topic_id = None


# ---- filing --------------------------------------------------------------------


def locate_excerpt(excerpt: str, segments: list[dict]) -> tuple[float | None, float | None]:
    """Find the transcript segment that best contains the excerpt."""
    if not excerpt or not segments:
        return None, None
    needle = excerpt.lower().strip()
    best, best_score = None, 0.0
    for seg in segments:
        hay = (seg["text"] or "").lower()
        if needle in hay:
            return seg.get("start_s"), seg.get("end_s")
        m = SequenceMatcher(None, needle, hay).find_longest_match(0, len(needle), 0, len(hay))
        score = m.size / max(len(needle), 1)
        if score > best_score:
            best, best_score = seg, score
    if best is not None and best_score >= 0.5:
        return best.get("start_s"), best.get("end_s")
    return None, None


def resolve_topic(conn, topic_id: int | None) -> int | None:
    """Follow merges: a topic merged into another stands for that one."""
    for _ in range(10):
        if topic_id is None:
            return None
        row = conn.execute("SELECT merged_into FROM topics WHERE id = ? AND deleted_at IS NULL", (topic_id,)).fetchone()
        if row is None:
            return None
        if row["merged_into"] is None:
            return topic_id
        topic_id = row["merged_into"]
    return topic_id


def _find_topic(conn, name: str) -> int | None:
    row = conn.execute(
        "SELECT id FROM topics WHERE name = ? COLLATE NOCASE AND deleted_at IS NULL", (name,)
    ).fetchone()
    if row:
        return resolve_topic(conn, row["id"])
    row = conn.execute(
        "SELECT a.topic_id FROM topic_aliases a JOIN topics t ON t.id = a.topic_id "
        "WHERE a.alias = ? COLLATE NOCASE AND t.deleted_at IS NULL",
        (name,),
    ).fetchone()
    return resolve_topic(conn, row["topic_id"]) if row else None


def file_entry(db: Database, entry_id: str, u: Understanding, segments: list[dict]) -> dict:
    """Store the understanding, link topics, add to-dos. Returns a summary of changes."""
    now = now_iso()
    created, linked = [], []
    with db.write() as conn:
        # Re-filing replaces this entry's earlier links and to-dos (never other entries').
        conn.execute("DELETE FROM entry_topics WHERE entry_id = ?", (entry_id,))
        # Open to-dos you've edited (notes, a date or topic you set) are kept;
        # an untouched one is kept only if Claude lists it again.
        earlier = {
            r["id"]: r
            for r in conn.execute(
                "SELECT id, text, notes, edited FROM todos"
                " WHERE entry_id = ? AND done_at IS NULL AND deleted_at IS NULL",
                (entry_id,),
            ).fetchall()
        }
        kept_texts = {_norm(r["text"]) for r in earlier.values()}
        relisted = {_norm(t.text) for t in u.todos}
        for todo_id, r in earlier.items():
            if not (r["notes"] or r["edited"]) and _norm(r["text"]) not in relisted:
                conn.execute("UPDATE todos SET deleted_at = ?, deleted_by = 'refile' WHERE id = ?", (now, todo_id))
                kept_texts.discard(_norm(r["text"]))

        name_to_id: dict[str, int] = {}
        pending_parents: list[tuple[int, str]] = []
        for t in u.topics:
            topic_id = None
            if t.existing_topic_id is not None:
                row = conn.execute(
                    "SELECT id, name FROM topics WHERE id = ? AND deleted_at IS NULL",
                    (resolve_topic(conn, t.existing_topic_id),),
                ).fetchone()
                if row:
                    topic_id = row["id"]
                    # Reuse with a new alias when Claude used a different name for it.
                    if t.name.strip().lower() != row["name"].lower() and not _find_topic(conn, t.name):
                        conn.execute(
                            "INSERT OR IGNORE INTO topic_aliases(topic_id, alias) VALUES (?, ?)",
                            (topic_id, t.name.strip()),
                        )
            if topic_id is None:
                topic_id = _find_topic(conn, t.name)
            if topic_id is None:
                cur = conn.execute(
                    "INSERT INTO topics(name, kind, description, created_at, updated_at, created_by_entry)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (t.name.strip(), t.kind, t.description, now, now, entry_id),
                )
                topic_id = cur.lastrowid
                created.append(t.name.strip())
                if t.parent:
                    pending_parents.append((topic_id, t.parent))
            name_to_id[t.name.strip().lower()] = topic_id
            start, end = locate_excerpt(t.excerpt, segments)
            conn.execute(
                "INSERT OR REPLACE INTO entry_topics(entry_id, topic_id, excerpt, start_s, end_s)"
                " VALUES (?, ?, ?, ?, ?)",
                (entry_id, topic_id, t.excerpt, start, end),
            )
            linked.append(topic_id)

        for topic_id, parent_name in pending_parents:
            parent_id = name_to_id.get(parent_name.strip().lower()) or _find_topic(conn, parent_name)
            if parent_id is None:
                cur = conn.execute(
                    "INSERT INTO topics(name, kind, created_at, updated_at, created_by_entry)"
                    " VALUES (?, 'topic', ?, ?, ?)",
                    (parent_name.strip(), now, now, entry_id),
                )
                parent_id = cur.lastrowid
                created.append(parent_name.strip())
                name_to_id[parent_name.strip().lower()] = parent_id
            if parent_id != topic_id:
                conn.execute("UPDATE topics SET parent_id = ? WHERE id = ?", (parent_id, topic_id))

        # Topics mentioned together get a co-occurrence link.
        unique = sorted(set(linked))
        for i, a in enumerate(unique):
            for b in unique[i + 1 :]:
                conn.execute(
                    "INSERT INTO topic_links(a_id, b_id, kind, weight) VALUES (?, ?, 'cooccur', 1)"
                    " ON CONFLICT(a_id, b_id, kind) DO UPDATE SET weight = weight + 1",
                    (a, b),
                )
        if unique:
            # Mentioning an archived topic again brings it back.
            conn.execute(
                f"UPDATE topics SET updated_at = ?, archived_at = NULL WHERE id IN ({','.join('?' * len(unique))})",
                (now, *unique),
            )

        for todo in u.todos:
            if _norm(todo.text) in kept_texts:
                continue
            topic_id = name_to_id.get(todo.topic.strip().lower()) if todo.topic else None
            if todo.topic and topic_id is None:
                topic_id = _find_topic(conn, todo.topic)
            conn.execute(
                "INSERT INTO todos(entry_id, text, due_date, topic_id, created_at) VALUES (?, ?, ?, ?, ?)",
                (entry_id, todo.text, _valid_date(todo.due_date), topic_id, now),
            )

        conn.execute(
            "UPDATE entries SET title = ?, summary = ?, key_points = ?, mood_valence = ?,"
            " mood_label = ?, people = ?, updated_at = ? WHERE id = ?",
            (
                u.title,
                u.summary,
                to_json(u.key_points),
                u.mood.valence,
                u.mood.label,
                to_json(u.people),
                now,
                entry_id,
            ),
        )
    return {"created_topics": created, "topic_ids": sorted(set(linked))}


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


def _valid_date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        return None
