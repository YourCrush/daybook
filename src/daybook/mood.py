"""The Mood screen: one point per entry, and what tends to come up with it.

All of this is counted from what's already stored; nothing here calls Claude.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta

from .db import Database

WORDS = {-2: "low", -1: "a bit low", 0: "steady", 1: "good", 2: "very good"}


def overview(db: Database, days: int = 28) -> dict:
    since = (date.today() - timedelta(days=days - 1)).isoformat()
    entries = db.all(
        """SELECT id, recorded_at, local_date, title, mood_valence AS valence, mood_label AS label
           FROM entries WHERE deleted_at IS NULL AND mood_valence IS NOT NULL AND local_date >= ?
           ORDER BY recorded_at""",
        (since,),
    )
    topics_by_entry: dict[str, list[dict]] = {}
    if entries:
        ids = [e["id"] for e in entries]
        rows = db.all(
            f"""SELECT et.entry_id, t.id, t.name FROM entry_topics et JOIN topics t ON t.id = et.topic_id
                WHERE t.deleted_at IS NULL AND et.entry_id IN ({','.join('?' * len(ids))})""",
            tuple(ids),
        )
        for r in rows:
            topics_by_entry.setdefault(r["entry_id"], []).append({"id": r["id"], "name": r["name"]})

    better = [e for e in entries if e["valence"] >= 1]
    harder = [e for e in entries if e["valence"] <= -1]
    return {
        "since": since,
        "days": days,
        "entries": entries,
        "summary": summary_sentence(entries, days),
        "better": _common_topics(better, entries, topics_by_entry),
        "harder": _common_topics(harder, entries, topics_by_entry),
        "better_count": len(better),
        "harder_count": len(harder),
        "labels": [{"label": w, "count": n} for w, n in _label_words(entries).most_common(8)],
    }


def _common_topics(group: list[dict], everything: list[dict], topics_by_entry: dict) -> list[dict]:
    """Topics that show up in at least two of these entries, and more often than usual."""
    if len(group) < 2:
        return []
    in_group, overall = Counter(), Counter()
    names = {}
    for e in everything:
        for t in topics_by_entry.get(e["id"], []):
            overall[t["id"]] += 1
            names[t["id"]] = t["name"]
    for e in group:
        for t in topics_by_entry.get(e["id"], []):
            in_group[t["id"]] += 1
    out = []
    for topic_id, n in in_group.most_common():
        share, base = n / len(group), overall[topic_id] / len(everything)
        if n >= 2 and share > base:
            out.append({"id": topic_id, "name": names[topic_id], "count": n, "of": len(group)})
    return out[:5]


def _label_words(entries: list[dict]) -> Counter:
    """Mood labels split into their words ("tired but relieved" counts tired and relieved)."""
    skip = {"but", "and", "a", "bit", "very", "quite", "slightly", "somewhat", "pretty", "more", "less", "of", "the", "yet"}
    words: Counter = Counter()
    for e in entries:
        for w in (e["label"] or "").lower().replace(",", " ").split():
            if w not in skip and len(w) > 2:
                words[w] += 1
    return words


def summary_sentence(entries: list[dict], days: int) -> str:
    period = {28: "the last 4 weeks", 91: "the last 3 months", 365: "the last year"}.get(days, f"the last {days} days")
    if not entries:
        return f"No entries with a mood in {period}."
    avg = sum(e["valence"] for e in entries) / len(entries)
    word = WORDS[max(-2, min(2, round(avg)))]
    n = len(entries)
    text = f"Mostly {word} over {period}, across {n} {'entry' if n == 1 else 'entries'}."
    lowest = min(entries, key=lambda e: (e["valence"], e["recorded_at"]))
    if lowest["valence"] < 0 and n > 1:
        when = date.fromisoformat(lowest["local_date"])
        text += f" Lowest on {when:%B} {when.day}" + (f": “{lowest['title']}”." if lowest["title"] else ".")
    return text
