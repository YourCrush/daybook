"""Rollups: weekly and monthly (and optionally daily) write-ups of your entries.

Claude writes the prose (the short version, a paragraph per topic, what's
carrying over). Mood by day and to-do counts are counted from the data when a
rollup is shown, so they're always current.

Scheduled rollups are written for the most recent finished period only (no
backfilling history), and only when that period has entries.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime, timedelta

from pydantic import BaseModel, Field

from . import pricing, prompts
from .db import Database, now_iso, to_json

log = logging.getLogger(__name__)

WEEKLY_HOUR = 20  # Sunday, 8 PM
DAILY_HOUR = 21  # 9 PM
MAX_DAYS = 400


class RollupError(ValueError):
    """Something to tell the user, like an empty date range."""


class TopicNote(BaseModel):
    topic: str = Field(description="Topic name, exactly as given")
    text: str


class RollupOut(BaseModel):
    short: str = Field(description="2 to 4 sentences: the period in short")
    by_topic: list[TopicNote]
    mood_note: str = Field(description="One sentence about how they felt over the period")
    going_forward: list[str] = Field(description="Open threads carrying into the next period")


# ---- periods ---------------------------------------------------------------------


def period_title(kind: str, start: date, end: date) -> str:
    if kind == "monthly":
        return f"{start:%B %Y}"
    if start == end:
        return f"{start:%A, %B} {start.day}"
    if start.month == end.month:
        return f"{start:%B} {start.day} to {end.day}"
    if start.year == end.year:
        return f"{start:%B} {start.day} to {end:%B} {end.day}"
    return f"{start:%B} {start.day}, {start.year} to {end:%B} {end.day}, {end.year}"


def due_periods(now: datetime, kinds: set[str]) -> list[tuple[str, date, date]]:
    """The most recent finished period of each kind."""
    today = now.date()
    out = []
    if "daily" in kinds:
        day = today if now.hour >= DAILY_HOUR else today - timedelta(days=1)
        out.append(("daily", day, day))
    if "weekly" in kinds:
        # Weeks run Monday to Sunday and are written Sunday evening.
        if today.weekday() == 6 and now.hour >= WEEKLY_HOUR:
            end = today
        else:
            end = today - timedelta(days=today.weekday() + 1)
        out.append(("weekly", end - timedelta(days=6), end))
    if "monthly" in kinds:
        end = today.replace(day=1) - timedelta(days=1)
        out.append(("monthly", end.replace(day=1), end))
    return out


def quick_periods(today: date) -> list[dict]:
    """Ready-made periods for the Rollups screen. Finished weeks and months file as
    weekly or monthly, so a scheduled one is never written for them again."""
    monday = today - timedelta(days=today.weekday())
    last_monday = monday - timedelta(days=7)
    first = today.replace(day=1)
    last_month_end = first - timedelta(days=1)
    return [
        {"key": "last_week", "label": "Last week", "kind": "weekly",
         "start": last_monday, "end": last_monday + timedelta(days=6)},
        {"key": "this_week", "label": "This week so far", "kind": "custom", "start": monday, "end": today},
        {"key": "last_month", "label": "Last month", "kind": "monthly",
         "start": last_month_end.replace(day=1), "end": last_month_end},
        {"key": "this_month", "label": "This month so far", "kind": "custom", "start": first, "end": today},
    ]


# ---- the service -----------------------------------------------------------------


class RollupService:
    def __init__(self, db: Database, settings, pipeline):
        self.db = db
        self.settings = settings
        self.pipeline = pipeline  # for its LLM, so tests can swap in a fake
        self._lock = threading.Lock()
        self._failed: dict[tuple, float] = {}

    # -- reading

    def list(self) -> list[dict]:
        return self.db.all(
            "SELECT id, kind, start_date, end_date, title, created_at FROM rollups"
            " WHERE deleted_at IS NULL ORDER BY start_date DESC, kind"
        )

    def get(self, rollup_id: int) -> dict | None:
        r = self.db.one("SELECT * FROM rollups WHERE id = ?", (rollup_id,))
        if r is None:
            return None
        r["content"] = _loads(r["content"])
        start, end = r["start_date"], r["end_date"]
        r["entries"] = self.db.all(
            f"""SELECT id, title, recorded_at FROM entries WHERE deleted_at IS NULL
                AND id IN ({','.join('?' * len(r['entry_ids'])) or "''"}) ORDER BY recorded_at""",
            tuple(r["entry_ids"]),
        )
        r["mood_by_day"] = self._mood_by_day(start, end) if r["kind"] != "monthly" else []
        r["mood_by_week"] = self._mood_by_week(start, end) if r["kind"] == "monthly" else []
        r["todos"] = self._todos(start, end)
        return r

    def _entries(self, start: str, end: str) -> list[dict]:
        return self.db.all(
            """SELECT id, recorded_at, local_date, title, summary, key_points, mood_valence, mood_label
               FROM entries WHERE deleted_at IS NULL AND title IS NOT NULL
               AND local_date BETWEEN ? AND ? ORDER BY recorded_at""",
            (start, end),
        )

    def _mood_by_day(self, start: str, end: str) -> list[dict]:
        rows = self.db.all(
            """SELECT local_date, avg(mood_valence) AS valence, group_concat(mood_label, '; ') AS labels
               FROM entries WHERE deleted_at IS NULL AND mood_valence IS NOT NULL
               AND local_date BETWEEN ? AND ? GROUP BY local_date""",
            (start, end),
        )
        by_day = {r["local_date"]: r for r in rows}
        out, d = [], date.fromisoformat(start)
        while d <= date.fromisoformat(end):
            r = by_day.get(d.isoformat())
            out.append({
                "date": d.isoformat(),
                "valence": round(r["valence"]) if r else None,
                "labels": r["labels"] if r else None,
            })
            d += timedelta(days=1)
        return out

    def _mood_by_week(self, start: str, end: str) -> list[dict]:
        days = self._mood_by_day(start, end)
        out = []
        for i in range(0, len(days), 7):
            chunk = [d for d in days[i : i + 7] if d["valence"] is not None]
            out.append({
                "start": days[i]["date"],
                "end": days[min(i + 6, len(days) - 1)]["date"],
                "valence": round(sum(d["valence"] for d in chunk) / len(chunk)) if chunk else None,
            })
        return out

    def _todos(self, start: str, end: str) -> dict:
        lo, hi = start, (date.fromisoformat(end) + timedelta(days=1)).isoformat()
        new = self.db.all(
            """SELECT t.id, t.text, t.done_at FROM todos t LEFT JOIN entries e ON e.id = t.entry_id
               WHERE t.deleted_at IS NULL AND (t.entry_id IS NULL OR e.deleted_at IS NULL)
               AND substr(t.created_at, 1, 10) >= ? AND substr(t.created_at, 1, 10) < ?""",
            (lo, hi),
        )
        finished = self.db.one(
            "SELECT count(*) AS n FROM todos WHERE deleted_at IS NULL AND substr(done_at, 1, 10) >= ? AND substr(done_at, 1, 10) < ?",
            (lo, hi),
        )["n"]
        return {
            "new": len(new),
            "finished": finished,
            "still_open": [t["text"] for t in new if not t["done_at"]][:6],
        }

    # -- writing

    def write(self, kind: str, start: date, end: date, replace_id: int | None = None) -> dict:
        """Write a rollup now. With replace_id, the old one moves to Trash once the new one is saved."""
        if end < start:
            raise RollupError("The end date is before the start date.")
        if (end - start).days > MAX_DAYS:
            raise RollupError("Pick a range of about a year or less.")
        if end > date.today():
            end = date.today()
        entries = self._entries(start.isoformat(), end.isoformat())
        if not entries:
            raise RollupError("There are no filed entries in those dates.")
        with self._lock:
            out = self._ask(kind, start, end, entries)
            topic_ids = {
                t["name"].lower(): t["id"]
                for t in self.db.all("SELECT id, name FROM topics WHERE deleted_at IS NULL")
            }
            content = {
                "short": out.short,
                "by_topic": [
                    {"topic": n.topic, "topic_id": topic_ids.get(n.topic.lower()), "text": n.text} for n in out.by_topic
                ],
                "mood_note": out.mood_note,
                "going_forward": out.going_forward,
            }
            with self.db.write() as conn:
                cur = conn.execute(
                    """INSERT INTO rollups(kind, start_date, end_date, title, content, entry_ids, model, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (kind, start.isoformat(), end.isoformat(), period_title(kind, start, end), to_json(content),
                     to_json([e["id"] for e in entries]), self._model(), now_iso()),
                )
                new_id = cur.lastrowid
                if replace_id:
                    conn.execute("UPDATE rollups SET deleted_at = ? WHERE id = ?", (now_iso(), replace_id))
        return self.get(new_id)

    def estimate(self, kind: str, start: date, end: date) -> dict:
        """What writing this rollup would involve: entry count and a rough cost range."""
        end = min(end, date.today())
        entries = self._entries(start.isoformat(), end.isoformat()) if end >= start else []
        model, local = self._model(), self._is_local()
        out = {"local": local, "entries": len(entries), "model": model, "title": period_title(kind, start, end),
               "start": start.isoformat(), "end": end.isoformat(), "low_usd": None, "high_usd": None}
        if entries and not local:
            chars = len(prompts.ROLLUP_SYSTEM) + len(self._prompt(kind, start, end, entries))
            low, high = pricing.estimate_usd(model, input_tokens=chars // 3, output_tokens=(1500, 5000))
            out["low_usd"], out["high_usd"] = low, high
        return out

    def rewrite(self, rollup_id: int) -> dict:
        r = self.db.one("SELECT * FROM rollups WHERE id = ? AND deleted_at IS NULL", (rollup_id,))
        if r is None:
            raise RollupError("That rollup no longer exists.")
        return self.write(r["kind"], date.fromisoformat(r["start_date"]), date.fromisoformat(r["end_date"]), rollup_id)

    def _prompt(self, kind: str, start: date, end: date, entries: list[dict]) -> str:
        ids = [e["id"] for e in entries]
        marks = ",".join("?" * len(ids))
        topics = self.db.all(
            f"""SELECT et.entry_id, t.name FROM entry_topics et JOIN topics t ON t.id = et.topic_id
                WHERE t.deleted_at IS NULL AND et.entry_id IN ({marks})""",
            tuple(ids),
        )
        answers = self.db.all(
            f"SELECT entry_id, question, answer FROM followups WHERE status = 'answered' AND entry_id IN ({marks})",
            tuple(ids),
        )
        todos = self._todos(start.isoformat(), end.isoformat())
        lines = [f"Period: {period_title(kind, start, end)} ({start.isoformat()} to {end.isoformat()}), a {kind} rollup.", ""]
        for e in entries:
            when = datetime.fromisoformat(e["recorded_at"])
            names = ", ".join(t["name"] for t in topics if t["entry_id"] == e["id"])
            lines.append(f"## {when:%A %B} {when.day}, {when:%I:%M %p}: {e['title']}")
            lines.append(f"Mood: {e['mood_valence']} ({e['mood_label']})  Topics: {names or '-'}")
            lines.append(e["summary"] or "")
            for p in e["key_points"] or []:
                lines.append(f"- {p}")
            for a in answers:
                if a["entry_id"] == e["id"]:
                    lines.append(f"Follow-up: {a['question']} Answer: {a['answer']}")
            lines.append("")
        lines.append(f"To-dos: {todos['new']} new, {todos['finished']} finished in this period.")
        if todos["still_open"]:
            lines.append("Still open: " + "; ".join(todos["still_open"]))
        return "\n".join(lines)

    def _is_local(self) -> bool:
        return getattr(self.pipeline.llm, "is_local", False)

    def _model(self) -> str:
        s = self.settings.get()
        return s.local_model if self._is_local() else s.models.rollups

    def _ask(self, kind: str, start: date, end: date, entries: list[dict]) -> RollupOut:
        return self.pipeline.llm.structured(
            task="rollup",
            model=self.settings.get().models.rollups,
            system=[{"type": "text", "text": prompts.ROLLUP_SYSTEM}],
            user=self._prompt(kind, start, end, entries),
            schema=RollupOut,
            effort="medium",
        )

    # -- schedule

    def run_due(self, now: datetime | None = None) -> list[int]:
        """Write any scheduled rollup that's due and missing. Returns new ids."""
        now = now or datetime.now().astimezone()
        s = self.settings.get().rollups
        kinds = {k for k in ("daily", "weekly", "monthly") if getattr(s, k)}
        written = []
        for kind, start, end in due_periods(now, kinds):
            key = (kind, start)
            if time.monotonic() - self._failed.get(key, -1e9) < 6 * 3600:
                continue  # failed recently; try again later
            exists = self.db.one(
                "SELECT 1 FROM rollups WHERE kind = ? AND start_date = ? AND deleted_at IS NULL",
                (kind, start.isoformat()),
            )
            if exists or not self._entries(start.isoformat(), end.isoformat()):
                continue
            try:
                written.append(self.write(kind, start, end)["id"])
                log.info("Wrote the %s rollup for %s", kind, start)
            except Exception:
                self._failed[key] = time.monotonic()
                log.exception("Couldn't write the %s rollup for %s", kind, start)
        return written

    def start(self) -> threading.Thread:
        def loop():
            time.sleep(60)  # let startup finish first
            while True:
                try:
                    self.run_due()
                except Exception:
                    log.exception("Rollup schedule check failed")
                time.sleep(15 * 60)

        t = threading.Thread(target=loop, name="rollups", daemon=True)
        t.start()
        return t


def _loads(value):
    import json

    return json.loads(value) if isinstance(value, str) else value
