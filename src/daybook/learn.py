"""Learning from edits: spot words you corrected by hand in a transcript.

When you change "north wind" to "Northwind", that's probably a name the speech
recognizer doesn't know. Daybook offers to add it to your vocabulary, with what
it heard as a "sounds like" spelling. It never adds anything on its own.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

from .db import Database, now_iso, to_json

MAX_WORDS = 4


def _words(text: str) -> list[str]:
    return text.split()


def _bare(text: str) -> str:
    return re.sub(r"[^\w\s']", "", text).strip()


def _plain(text: str) -> str:
    return " ".join(_bare(text).lower().split())


def substitutions(old: str, new: str) -> list[tuple[str, str]]:
    """Short phrases replaced by other short phrases, ignoring case and punctuation."""
    a, b = _words(old), _words(new)
    out = []
    matcher = SequenceMatcher(None, [w.lower() for w in a], [w.lower() for w in b], autojunk=False)
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op != "replace":
            continue
        heard, corrected = _bare(" ".join(a[i1:i2])), _bare(" ".join(b[j1:j2]))
        if not heard or not corrected:
            continue
        if i2 - i1 > MAX_WORDS or j2 - j1 > MAX_WORDS:
            continue
        if _plain(heard) == _plain(corrected):
            continue  # only case or punctuation changed
        out.append((heard, corrected))
    return out


def vocabulary_suggestions(db: Database, edits: list[tuple[str, str]]) -> list[dict]:
    """Turn segment edits (old text, new text) into vocabulary offers not already known."""
    vocab = {v["term"].lower(): v for v in db.all("SELECT term, sounds_like FROM vocabulary")}
    seen, out = set(), []
    for old, new in edits:
        for heard, corrected in substitutions(old, new):
            key = (heard.lower(), corrected.lower())
            if key in seen:
                continue
            seen.add(key)
            if heard.lower() in vocab:
                continue  # changing a known word into something else isn't a mishearing
            known = vocab.get(corrected.lower())
            if known and heard.lower() in {s.lower() for s in known["sounds_like"] or []}:
                continue
            out.append({"heard": heard, "corrected": corrected, "known_term": bool(known)})
    return out[:5]


def learn(db: Database, heard: str, corrected: str) -> dict:
    """Add `corrected` to the vocabulary (or extend it) with `heard` as a sounds-like."""
    heard, corrected = heard.strip(), corrected.strip()
    row = db.one("SELECT * FROM vocabulary WHERE term = ? COLLATE NOCASE", (corrected,))
    with db.write() as conn:
        if row:
            sounds = list(row["sounds_like"] or [])
            if heard.lower() not in {s.lower() for s in sounds}:
                sounds.append(heard)
            conn.execute("UPDATE vocabulary SET sounds_like = ? WHERE id = ?", (to_json(sounds), row["id"]))
        else:
            conn.execute(
                "INSERT INTO vocabulary(term, sounds_like, note, created_at) VALUES (?, ?, NULL, ?)",
                (corrected, to_json([heard]), now_iso()),
            )
    return db.one("SELECT * FROM vocabulary WHERE term = ? COLLATE NOCASE", (corrected,))
