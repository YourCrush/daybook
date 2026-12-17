"""Chat with your notes: Claude (or the local model) answers using tools over the journal, citing lines.

Notes reach Claude as ``search_result`` blocks with citations enabled, so every
claim in the answer comes back with the exact passage it cites. Each passage's
``source`` encodes where it lives (``entry:<id>:<first line>`` or
``entry:<id>:summary``), which turns a citation into a link to that line.

A turn runs on a background thread. The UI polls the chat and shows the partial
answer and what Claude is looking at while it works.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import date, datetime

from . import prompts
from .db import Database, now_iso
from .llm import LLMError, NoApiKey
from .search import HL_END, HL_START, Filters, search
from .topics import detail as topic_detail

log = logging.getLogger(__name__)

MAX_TOOL_ROUNDS = 10

TOOLS = [
    {
        "name": "search_notes",
        "description": (
            "Search the journal by words and meaning. Returns matching passages from entries, "
            "newest-relevant first, each with its date and title. Use short keyword-style queries; "
            "run several searches with different wording for broad questions."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "What to look for"},
                "since": {"type": "string", "description": "Only entries on or after this date (YYYY-MM-DD)"},
                "until": {"type": "string", "description": "Only entries on or before this date (YYYY-MM-DD)"},
                "topic": {"type": "string", "description": "Only entries filed under this topic (or its sub-topics)"},
                "mood": {"type": "string", "enum": ["low", "neutral", "high"]},
                "exact_words": {"type": "boolean", "description": "Match the exact words only"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 15},
            },
            "required": ["query"],
        },
    },
    {
        "name": "get_entry",
        "description": "Read one entry in full: date, mood, topics, to-dos, summary and the whole transcript.",
        "input_schema": {
            "type": "object",
            "properties": {"entry_id": {"type": "string"}},
            "required": ["entry_id"],
        },
    },
    {
        "name": "get_topic",
        "description": (
            "Look up a topic (project, person, place or theme) by name: its summary, parent, "
            "sub-topics, related topics, and every entry that mentions it with the excerpt."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
    },
    {
        "name": "list_topics",
        "description": "List every topic with its kind, parent and number of entries.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_todos",
        "description": "List to-dos extracted from entries, with due dates and the entry each came from.",
        "input_schema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["open", "done", "all"]},
                "topic": {"type": "string"},
            },
        },
    },
    {
        "name": "get_mood_series",
        "description": "Mood per entry over a date range: valence from -2 (low) to +2 (high) and a short label.",
        "input_schema": {
            "type": "object",
            "properties": {
                "since": {"type": "string", "description": "YYYY-MM-DD"},
                "until": {"type": "string", "description": "YYYY-MM-DD"},
            },
        },
    },
    {
        "name": "list_rollups",
        "description": "List the weekly, monthly and other rollups (write-ups of a period) with their date ranges and short summaries.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_rollup",
        "description": "Read one rollup in full: the period in short, a note per topic, mood, and what was carrying over.",
        "input_schema": {
            "type": "object",
            "properties": {"rollup_id": {"type": "integer"}},
            "required": ["rollup_id"],
        },
    },
]

TOOL_LABELS = {
    "search_notes": lambda i: f"Searching your notes for “{i.get('query', '')}”",
    "get_entry": lambda i: "Reading an entry",
    "get_topic": lambda i: f"Looking at {i.get('name', 'a topic')}",
    "list_topics": lambda i: "Looking over your topics",
    "list_todos": lambda i: "Checking your to-dos",
    "get_mood_series": lambda i: "Looking at your mood",
    "list_rollups": lambda i: "Looking over your rollups",
    "get_rollup": lambda i: "Reading a rollup",
}


class ChatBusy(RuntimeError):
    pass


class ChatService:
    def __init__(self, db: Database, pipeline, settings):
        self.db = db
        self.pipeline = pipeline
        self.settings = settings
        self._lock = threading.Lock()
        self._live: dict[int, dict] = {}  # message id -> {"text": ..., "steps": [...]}

    # ---- storage ---------------------------------------------------------

    def list_chats(self) -> list[dict]:
        return self.db.all(
            "SELECT id, title, pinned, created_at, updated_at FROM chats"
            " WHERE deleted_at IS NULL ORDER BY pinned DESC, updated_at DESC"
        )

    def get_chat(self, chat_id: int) -> dict | None:
        chat = self.db.one("SELECT * FROM chats WHERE id = ?", (chat_id,))
        if chat is None:
            return None
        rows = self.db.all(
            "SELECT id, role, display, status, error, created_at FROM chat_messages WHERE chat_id = ? ORDER BY id",
            (chat_id,),
        )
        for row in rows:
            live = self._live.get(row["id"])
            if live is not None and row["status"] == "working":
                row["display"] = {"blocks": [{"text": live["text"], "citations": []}], "steps": live["steps"]}
        return chat | {"messages": rows}

    def create_chat(self, title: str) -> int:
        with self.db.write() as conn:
            cur = conn.execute(
                "INSERT INTO chats(title, created_at, updated_at) VALUES (?, ?, ?)",
                (title, now_iso(), now_iso()),
            )
            return cur.lastrowid

    def update_chat(self, chat_id: int, **fields) -> None:
        allowed = {k: v for k, v in fields.items() if k in ("title", "pinned", "deleted_at")}
        if not allowed:
            return
        sets = ", ".join(f"{k} = ?" for k in allowed)
        with self.db.write() as conn:
            conn.execute(f"UPDATE chats SET {sets} WHERE id = ?", (*allowed.values(), chat_id))

    # ---- asking ----------------------------------------------------------

    def ask(self, chat_id: int | None, question: str, background: bool = True) -> dict:
        question = question.strip()
        if not question:
            raise ValueError("Type a question first.")
        if chat_id is None:
            chat_id = self.create_chat(_title_from(question))
        with self._lock:
            busy = self.db.one(
                "SELECT id FROM chat_messages WHERE chat_id = ? AND status = 'working'", (chat_id,)
            )
            if busy:
                raise ChatBusy("Daybook is still answering the last question.")
            with self.db.write() as conn:
                conn.execute(
                    "INSERT INTO chat_messages(chat_id, role, content, display, created_at) VALUES (?,?,?,?,?)",
                    (chat_id, "user", json.dumps([{"type": "text", "text": question}]),
                     json.dumps({"blocks": [{"text": question, "citations": []}]}), now_iso()),
                )
                cur = conn.execute(
                    "INSERT INTO chat_messages(chat_id, role, content, status, created_at) VALUES (?,?,?,?,?)",
                    (chat_id, "assistant", "[]", "working", now_iso()),
                )
                message_id = cur.lastrowid
                conn.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (now_iso(), chat_id))
            self._live[message_id] = {"text": "", "steps": []}
        if background:
            threading.Thread(target=self._answer, args=(chat_id, message_id), daemon=True).start()
        else:
            self._answer(chat_id, message_id)
        return {"chat_id": chat_id, "message_id": message_id}

    def _history(self, chat_id: int, before_id: int) -> list[dict]:
        """The API conversation so far. A user row holds one message's content; an
        assistant row holds the list of messages that turn produced (tool rounds too)."""
        messages: list[dict] = []
        for row in self.db.all(
            "SELECT role, content, status FROM chat_messages WHERE chat_id = ? AND id < ? ORDER BY id",
            (chat_id, before_id),
        ):
            if row["role"] == "user":
                messages.append({"role": "user", "content": row["content"]})
            elif row["status"] == "done":
                messages.extend(row["content"])
            else:
                # An unanswered question stays in the record but not in the conversation.
                if messages and messages[-1]["role"] == "user":
                    messages.pop()
        return messages

    def _answer(self, chat_id: int, message_id: int) -> None:
        live = self._live[message_id]
        produced: list[dict] = []
        try:
            messages = self._history(chat_id, message_id)
            today = date.today()
            system = [
                {"type": "text", "text": prompts.CHAT_SYSTEM},
                {"type": "text", "text": f"Today is {today:%A, %B %d, %Y} ({today.isoformat()})."},
            ]
            final = None
            for _ in range(MAX_TOOL_ROUNDS):
                turn = self.pipeline.llm.stream_turn(
                    task="chat",
                    model=self.settings.get().models.chat,
                    system=system,
                    tools=TOOLS,
                    messages=messages + produced,
                    on_text=lambda t: live.__setitem__("text", live["text"] + t),
                )
                message = {"role": "assistant", "content": turn["content"]}
                if "local_text" in turn:
                    message["local_text"] = turn["local_text"]
                produced.append(message)
                final = turn
                if turn["stop_reason"] != "tool_use":
                    break
                results = []
                for block in turn["content"]:
                    if block.get("type") != "tool_use":
                        continue
                    label = TOOL_LABELS.get(block["name"], lambda i: "Looking something up")(block["input"])
                    live["steps"].append(label)
                    live["text"] = ""
                    results.append(self._run_tool(block))
                produced.append({"role": "user", "content": results})
            else:
                raise LLMError("This question needed too many lookups. Try asking it more narrowly.")

            if final["stop_reason"] == "refusal":
                raise LLMError("Claude declined to answer this question.")
            display = self._display(final.get("display_content") or final["content"], live["steps"])
            if final["stop_reason"] == "max_tokens":
                display["blocks"].append({"text": "\n\n*(The answer was cut off because it ran long.)*", "citations": []})
            self._finish(message_id, chat_id, "done", produced, display, None)
        except NoApiKey as e:
            self._finish(message_id, chat_id, "failed", produced, None, str(e).replace("finish processing entries", "chat"))
        except LLMError as e:
            self._finish(message_id, chat_id, "failed", produced, None, str(e))
        except Exception as e:
            log.exception("Chat turn failed")
            self._finish(message_id, chat_id, "failed", produced, None, f"Something went wrong: {e}")

    def _finish(self, message_id, chat_id, status, produced, display, error) -> None:
        with self.db.write() as conn:
            conn.execute(
                "UPDATE chat_messages SET content = ?, display = ?, status = ?, error = ? WHERE id = ?",
                (json.dumps(produced if status == "done" else []), json.dumps(display) if display else None,
                 status, error, message_id),
            )
            conn.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (now_iso(), chat_id))
        self._live.pop(message_id, None)

    # ---- display -----------------------------------------------------------

    def _display(self, content: list[dict], steps: list[str]) -> dict:
        blocks, entries = [], {}
        for block in content:
            if block.get("type") != "text":
                continue
            cites = []
            for c in block.get("citations") or []:
                ref = self._citation_ref(c)
                if ref and ref not in cites:
                    cites.append(ref)
                    entries[ref["entry_id"]] = True
            blocks.append({"text": block.get("text", ""), "citations": cites})
        return {"blocks": blocks, "steps": steps, "entries_used": list(entries)}

    def _citation_ref(self, c: dict) -> dict | None:
        source = c.get("source") or ""
        if not source.startswith("entry:"):
            return None
        _, entry_id, where = (source.split(":", 2) + ["", ""])[:3]
        e = self.db.one("SELECT id, title, recorded_at FROM entries WHERE id = ?", (entry_id,))
        if e is None:
            return None
        segment = None
        start_s = None
        if where.isdigit():
            segment = int(where) + int(c.get("start_block_index") or 0)
            row = self.db.one(
                "SELECT start_s FROM entry_segments WHERE entry_id = ? AND idx = ?", (entry_id, segment)
            )
            start_s = row["start_s"] if row else None
        return {
            "entry_id": entry_id,
            "title": e["title"],
            "recorded_at": e["recorded_at"],
            "segment": segment,
            "start_s": start_s,
            "cited_text": (c.get("cited_text") or "")[:300],
        }

    # ---- tools ---------------------------------------------------------------

    def _run_tool(self, block: dict) -> dict:
        name, args = block["name"], block.get("input") or {}
        try:
            content = getattr(self, f"_tool_{name}")(**args)
            is_error = False
        except AttributeError:
            content, is_error = [{"type": "text", "text": f"Unknown tool {name}."}], True
        except Exception as e:
            log.exception("Tool %s failed", name)
            content, is_error = [{"type": "text", "text": f"The lookup failed: {e}"}], True
        result = {"type": "tool_result", "tool_use_id": block["id"], "content": content}
        if is_error:
            result["is_error"] = True
        return result

    def _topic_id(self, name: str | None) -> int | None:
        if not name:
            return None
        row = self.db.one(
            "SELECT id FROM topics WHERE name = ? COLLATE NOCASE AND deleted_at IS NULL", (name,)
        ) or self.db.one("SELECT topic_id AS id FROM topic_aliases WHERE alias = ?", (name,))
        return row["id"] if row else None

    def _entry_heading(self, entry_id: str) -> str:
        e = self.db.one("SELECT title, recorded_at FROM entries WHERE id = ?", (entry_id,))
        when = datetime.fromisoformat(e["recorded_at"])
        return f"{when:%a %b %d, %Y %I:%M %p} — {e['title'] or 'Untitled entry'}"

    def _passage(self, entry_id: str, first: int, last: int) -> dict | None:
        segs = self.db.all(
            "SELECT idx, text FROM entry_segments WHERE entry_id = ? AND idx BETWEEN ? AND ? ORDER BY idx",
            (entry_id, first, last),
        )
        if not segs:
            return None
        return {
            "type": "search_result",
            "source": f"entry:{entry_id}:{segs[0]['idx']}",
            "title": self._entry_heading(entry_id) + f" [entry_id {entry_id}]",
            "content": [{"type": "text", "text": s["text"]} for s in segs],
            "citations": {"enabled": True},
        }

    def _tool_search_notes(self, query: str, since=None, until=None, topic=None, mood=None,
                           exact_words=False, limit=8) -> list[dict]:
        topic_id = self._topic_id(topic)
        if topic and topic_id is None:
            return [{"type": "text", "text": f"There's no topic called “{topic}”. Try list_topics."}]
        pipeline = self.pipeline
        found = search(
            self.db, pipeline.embedder(), pipeline.vectors, query, exact=bool(exact_words),
            filters=Filters(since=since, until=until, topic_id=topic_id, mood=mood),
            limit=max(1, min(int(limit or 8), 15)),
        )
        blocks: list[dict] = []
        for r in found["results"]:
            seg = r["segment"]
            if seg is None:
                e = self.db.one("SELECT summary FROM entries WHERE id = ?", (r["id"],))
                blocks.append({
                    "type": "search_result",
                    "source": f"entry:{r['id']}:summary",
                    "title": self._entry_heading(r["id"]) + f" [entry_id {r['id']}] (summary)",
                    "content": [{"type": "text", "text": e["summary"] or strip_highlights(r["snippet"])}],
                    "citations": {"enabled": True},
                })
            else:
                # The matched line with a little context either side.
                passage = self._passage(r["id"], max(0, seg - 2), seg + 3)
                if passage:
                    blocks.append(passage)
        if not blocks:
            return [{"type": "text", "text": "No matching entries."}]
        return blocks

    def _tool_get_entry(self, entry_id: str) -> list[dict]:
        e = self.db.one("SELECT * FROM entries WHERE id = ? AND deleted_at IS NULL", (entry_id,))
        if e is None:
            return [{"type": "text", "text": f"No entry with id {entry_id}."}]
        topics = self.db.all(
            "SELECT t.name FROM entry_topics et JOIN topics t ON t.id = et.topic_id WHERE et.entry_id = ?",
            (entry_id,),
        )
        todos = self.db.all(
            "SELECT text, due_date, done_at FROM todos WHERE entry_id = ? AND deleted_at IS NULL", (entry_id,)
        )
        info = {
            "entry_id": entry_id,
            "recorded": self._entry_heading(entry_id),
            "mood": {"valence": e["mood_valence"], "label": e["mood_label"]},
            "topics": [t["name"] for t in topics],
            "todos": [{"text": t["text"], "due": t["due_date"], "done": bool(t["done_at"])} for t in todos],
        }
        answers = self.db.all(
            "SELECT question, answer FROM followups WHERE entry_id = ? AND status = 'answered' ORDER BY idx",
            (entry_id,),
        )
        if answers:
            info["follow_up_answers"] = [{"question": a["question"], "answer": a["answer"]} for a in answers]
        blocks = [{"type": "text", "text": json.dumps(info, ensure_ascii=False)}]
        if e["summary"]:
            blocks.append({
                "type": "search_result",
                "source": f"entry:{entry_id}:summary",
                "title": self._entry_heading(entry_id) + " (summary)",
                "content": [{"type": "text", "text": e["summary"]}],
                "citations": {"enabled": True},
            })
        n = self.db.one("SELECT max(idx) AS n FROM entry_segments WHERE entry_id = ?", (entry_id,))["n"]
        if n is not None:
            passage = self._passage(entry_id, 0, n)
            passage["title"] = self._entry_heading(entry_id) + " (full transcript)"
            blocks.append(passage)
        return blocks

    def _tool_get_topic(self, name: str) -> list[dict]:
        topic_id = self._topic_id(name)
        if topic_id is None:
            return [{"type": "text", "text": f"There's no topic called “{name}”. Try list_topics or search_notes."}]
        t = topic_detail(self.db, topic_id, mention_limit=30)
        info = {
            "name": t["name"],
            "kind": t["kind"],
            "part_of": " / ".join(a["name"] for a in t["breadcrumb"]) or None,
            "description": t["description"],
            "summary": t["summary"],
            "also_called": t["aliases"],
            "sub_topics": [c["name"] for c in t["children"]],
            "related": [r["name"] for r in t["related"]],
            "entry_count": t["entry_count"],
        }
        blocks = [{"type": "text", "text": json.dumps(info, ensure_ascii=False)}]
        for m in t["mentions"]:
            if not m["excerpt"]:
                continue
            blocks.append({
                "type": "search_result",
                "source": f"entry:{m['entry_id']}:summary",
                "title": self._entry_heading(m["entry_id"]) + f" [entry_id {m['entry_id']}] (excerpt about {t['name']})",
                "content": [{"type": "text", "text": m["excerpt"]}],
                "citations": {"enabled": True},
            })
        return blocks

    def _tool_list_topics(self) -> list[dict]:
        rows = self.db.all(
            """SELECT t.name, t.kind, p.name AS parent,
                      (SELECT count(*) FROM entry_topics et JOIN entries e ON e.id = et.entry_id
                        WHERE et.topic_id = t.id AND e.deleted_at IS NULL) AS entries
               FROM topics t LEFT JOIN topics p ON p.id = t.parent_id
               WHERE t.deleted_at IS NULL AND t.archived_at IS NULL ORDER BY entries DESC"""
        )
        lines = [f"{r['name']} | {r['kind']} | part of: {r['parent'] or '-'} | {r['entries']} entries" for r in rows]
        return [{"type": "text", "text": "\n".join(lines) or "No topics yet."}]

    def _tool_list_todos(self, status: str = "open", topic: str | None = None) -> list[dict]:
        where = ["t.deleted_at IS NULL", "(t.entry_id IS NULL OR e.deleted_at IS NULL)"]
        params: list = []
        if status == "open":
            where.append("t.done_at IS NULL")
        elif status == "done":
            where.append("t.done_at IS NOT NULL")
        if topic:
            topic_id = self._topic_id(topic)
            if topic_id is None:
                return [{"type": "text", "text": f"There's no topic called “{topic}”."}]
            where.append("t.topic_id = ?")
            params.append(topic_id)
        rows = self.db.all(
            f"""SELECT t.text, t.notes, t.due_date, t.done_at, tp.name AS topic, t.entry_id
                FROM todos t LEFT JOIN entries e ON e.id = t.entry_id LEFT JOIN topics tp ON tp.id = t.topic_id
                WHERE {' AND '.join(where)} ORDER BY coalesce(e.recorded_at, t.created_at) DESC LIMIT 100""",
            tuple(params),
        )
        out = [
            {"todo": r["text"], "notes": r["notes"], "due": r["due_date"],
             "done": r["done_at"][:10] if r["done_at"] else None, "topic": r["topic"],
             "from_entry": self._entry_heading(r["entry_id"]) if r["entry_id"] else "added by hand",
             "entry_id": r["entry_id"]}
            for r in rows
        ]
        return [{"type": "text", "text": json.dumps(out, ensure_ascii=False) if out else "No to-dos match."}]

    def _tool_get_mood_series(self, since: str | None = None, until: str | None = None) -> list[dict]:
        where, params = ["deleted_at IS NULL", "mood_valence IS NOT NULL"], []
        if since:
            where.append("local_date >= ?")
            params.append(since)
        if until:
            where.append("local_date <= ?")
            params.append(until)
        rows = self.db.all(
            f"SELECT id, local_date, recorded_at, title, mood_valence, mood_label FROM entries"
            f" WHERE {' AND '.join(where)} ORDER BY recorded_at",
            tuple(params),
        )
        out = [
            {"date": r["local_date"], "entry": r["title"], "entry_id": r["id"],
             "valence": r["mood_valence"], "label": r["mood_label"]}
            for r in rows
        ]
        return [{"type": "text", "text": json.dumps(out, ensure_ascii=False) if out else "No entries in that range."}]

    def _tool_list_rollups(self) -> list[dict]:
        rows = self.db.all(
            "SELECT id, kind, start_date, end_date, title, content FROM rollups WHERE deleted_at IS NULL"
            " ORDER BY start_date DESC LIMIT 60"
        )
        out = [
            {"rollup_id": r["id"], "kind": r["kind"], "from": r["start_date"], "to": r["end_date"],
             "title": r["title"], "short": (r["content"] or {}).get("short")}
            for r in rows
        ]
        return [{"type": "text", "text": json.dumps(out, ensure_ascii=False) if out else "No rollups yet."}]

    def _tool_get_rollup(self, rollup_id: int) -> list[dict]:
        r = self.db.one("SELECT * FROM rollups WHERE id = ? AND deleted_at IS NULL", (rollup_id,))
        if r is None:
            return [{"type": "text", "text": f"No rollup with id {rollup_id}."}]
        info = {"kind": r["kind"], "from": r["start_date"], "to": r["end_date"], "title": r["title"],
                **(r["content"] or {}), "entry_ids": r["entry_ids"]}
        return [{"type": "text", "text": json.dumps(info, ensure_ascii=False)}]


def _title_from(question: str) -> str:
    title = " ".join(question.split())
    return title if len(title) <= 60 else title[:57].rstrip() + "…"


def strip_highlights(text: str) -> str:
    return text.replace(HL_START, "").replace(HL_END, "")
