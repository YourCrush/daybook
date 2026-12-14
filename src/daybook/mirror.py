"""One-way Markdown mirror of entries and topics, with Obsidian-style [[links]].

The database is the source of truth. These files are rewritten whenever an
entry or topic changes, so edits made to them directly are overwritten. The
notes folder opens as an Obsidian vault.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from pathlib import Path

from .config import contained
from .db import Database

log = logging.getLogger(__name__)

_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f\[\]#^]')


def safe_name(text: str, limit: int = 80) -> str:
    cleaned = _UNSAFE.sub("", text).strip().rstrip(".")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return (cleaned[:limit].rstrip() or "Untitled")


def fmt_time(seconds: float | None) -> str:
    if seconds is None:
        return ""
    s = int(seconds)
    return f"{s // 60}:{s % 60:02d}"


class Mirror:
    def __init__(self, db: Database, notes_dir: Path):
        self.db = db
        self.root = notes_dir

    def _write(self, table: str, row_id, old_rel: str | None, new_rel: str, text: str) -> None:
        path = contained(self.root, new_rel, (".md",))
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        old = contained(self.root, old_rel, (".md",)) if old_rel and old_rel != new_rel else None
        if old is not None:
            old.unlink(missing_ok=True)
        if old_rel != new_rel:
            with self.db.write() as conn:
                conn.execute(f"UPDATE {table} SET mirror_path = ? WHERE id = ?", (new_rel, row_id))

    def remove_entry(self, entry_id: str) -> None:
        row = self.db.one("SELECT mirror_path FROM entries WHERE id = ?", (entry_id,))
        if row and row["mirror_path"]:
            old = contained(self.root, row["mirror_path"], (".md",))
            if old is not None:
                old.unlink(missing_ok=True)
            with self.db.write() as conn:
                conn.execute("UPDATE entries SET mirror_path = NULL WHERE id = ?", (entry_id,))

    # ---- entries -------------------------------------------------------

    def entry_note_name(self, e: dict) -> str:
        when = datetime.fromisoformat(e["recorded_at"])
        return f"{when:%Y-%m-%d %H%M} {safe_name(e['title'] or 'Untitled entry')}"

    def write_entry(self, entry_id: str) -> None:
        try:
            self._write_entry(entry_id)
        except OSError:
            log.exception("Couldn't write the Markdown note for %s", entry_id)

    def _write_entry(self, entry_id: str) -> None:
        e = self.db.one("SELECT * FROM entries WHERE id = ?", (entry_id,))
        if not e or e["deleted_at"] or not e["title"]:
            return
        when = datetime.fromisoformat(e["recorded_at"])
        topics = self.db.all(
            "SELECT t.name, et.excerpt FROM entry_topics et JOIN topics t ON t.id = et.topic_id"
            " WHERE et.entry_id = ? ORDER BY t.name",
            (entry_id,),
        )
        todos = self.db.all(
            "SELECT text, due_date, done_at FROM todos WHERE entry_id = ? AND deleted_at IS NULL",
            (entry_id,),
        )
        segments = self.db.all(
            "SELECT text, start_s FROM entry_segments WHERE entry_id = ? ORDER BY idx", (entry_id,)
        )
        lines = [
            "---",
            f"daybook_id: {e['id']}",
            f"recorded: {e['recorded_at']}",
            f"mood: {e['mood_valence']}" + (f" ({e['mood_label']})" if e["mood_label"] else ""),
            "---",
            "",
            f"# {e['title']}",
            "",
            f"*{when:%A, %B %d, %Y at %I:%M %p}*",
            "",
            e["summary"] or "",
            "",
        ]
        if e["key_points"]:
            lines += [f"- {p}" for p in e["key_points"]] + [""]
        if topics:
            lines += ["## Topics", ""]
            lines += [f"- [[{safe_name(t['name'])}]]" for t in topics] + [""]
        if todos:
            lines += ["## To-dos", ""]
            for t in todos:
                box = "x" if t["done_at"] else " "
                due = f" (due {t['due_date']})" if t["due_date"] else ""
                lines.append(f"- [{box}] {t['text']}{due}")
            lines.append("")
        answers = self.db.all(
            "SELECT question, answer FROM followups WHERE entry_id = ? AND status = 'answered' ORDER BY idx",
            (entry_id,),
        )
        if answers:
            lines += ["## Follow-up questions", ""]
            for a in answers:
                lines += [f"**{a['question']}**", "", a["answer"], ""]
        lines += ["## Transcript", ""]
        if segments:
            for s in segments:
                stamp = f"`{fmt_time(s['start_s'])}` " if s["start_s"] is not None else ""
                lines += [f"{stamp}{s['text']}", ""]
        else:
            lines += [e["transcript"] or "", ""]
        rel = f"Entries/{when:%Y}/{when:%m}/{self.entry_note_name(e)}.md"
        self._write("entries", entry_id, e["mirror_path"], rel, "\n".join(lines))

    # ---- topics --------------------------------------------------------

    def write_topic(self, topic_id: int) -> None:
        try:
            self._write_topic(topic_id)
        except OSError:
            log.exception("Couldn't write the Markdown note for topic %s", topic_id)

    def _write_topic(self, topic_id: int) -> None:
        t = self.db.one(
            "SELECT t.*, p.name AS parent_name FROM topics t LEFT JOIN topics p ON p.id = t.parent_id"
            " WHERE t.id = ?",
            (topic_id,),
        )
        if not t or t["deleted_at"]:
            return
        aliases = [r["alias"] for r in self.db.all("SELECT alias FROM topic_aliases WHERE topic_id = ?", (topic_id,))]
        children = self.db.all(
            "SELECT name FROM topics WHERE parent_id = ? AND deleted_at IS NULL ORDER BY name", (topic_id,)
        )
        entries = self.db.all(
            "SELECT e.id, e.title, e.recorded_at, et.excerpt FROM entry_topics et"
            " JOIN entries e ON e.id = et.entry_id"
            " WHERE et.topic_id = ? AND e.deleted_at IS NULL ORDER BY e.recorded_at DESC",
            (topic_id,),
        )
        lines = ["---", f"daybook_topic_id: {t['id']}", f"kind: {t['kind']}"]
        if aliases:
            lines.append("aliases: [" + ", ".join(f'"{a}"' for a in aliases) + "]")
        lines += ["---", "", f"# {t['name']}", ""]
        if t["parent_name"]:
            lines += [f"Part of [[{safe_name(t['parent_name'])}]]", ""]
        if t["description"]:
            lines += [t["description"], ""]
        if t["summary"]:
            lines += ["## Summary", "", t["summary"], ""]
        if children:
            lines += ["## Subtopics", ""] + [f"- [[{safe_name(c['name'])}]]" for c in children] + [""]
        lines += ["## Mentions", ""]
        for e in entries:
            when = datetime.fromisoformat(e["recorded_at"])
            note = self.entry_note_name(e)
            excerpt = f": “{e['excerpt']}”" if e["excerpt"] else ""
            lines.append(f"- [[{note}|{when:%b %d, %Y}: {e['title'] or 'Untitled'}]]{excerpt}")
        lines.append("")
        rel = f"Topics/{safe_name(t['name'])}.md"
        self._write("topics", topic_id, t["mirror_path"], rel, "\n".join(lines))
