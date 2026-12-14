"""Follow-up questions: at most three per entry, asked once, after it's filed.

Answers are kept with the entry. When you finish the round with at least one
answer, the entry is understood again with your answers included, so they can
change its summary, to-dos and topics.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from .db import Database, now_iso


class FollowupError(ValueError):
    """Something the user should be told, like answering a question twice."""


def for_entry(db: Database, entry_id: str) -> list[dict]:
    return db.all(
        "SELECT id, idx, question, about, start_s, answer, status, answered_at FROM followups"
        " WHERE entry_id = ? ORDER BY idx",
        (entry_id,),
    )


def pending(db: Database, days: int = 7) -> list[dict]:
    """Entries from the last week that still have unanswered questions."""
    since = (datetime.now().astimezone() - timedelta(days=days)).isoformat(timespec="seconds")
    return db.all(
        """SELECT e.id AS entry_id, e.title, e.recorded_at, count(f.id) AS open_questions,
                  (SELECT question FROM followups f2 WHERE f2.entry_id = e.id AND f2.status = 'open'
                   ORDER BY f2.idx LIMIT 1) AS first_question
           FROM followups f JOIN entries e ON e.id = f.entry_id
           WHERE f.status = 'open' AND e.deleted_at IS NULL AND e.status = 'done' AND e.recorded_at >= ?
           GROUP BY e.id ORDER BY e.recorded_at DESC""",
        (since,),
    )


def _get_open(db: Database, followup_id: int) -> dict:
    row = db.one("SELECT * FROM followups WHERE id = ?", (followup_id,))
    if row is None:
        raise FollowupError("That question no longer exists.")
    if row["status"] != "open":
        raise FollowupError("That question was already answered or skipped.")
    return row


def answer(db: Database, followup_id: int, text: str) -> dict:
    text = text.strip()
    if not text:
        raise FollowupError("Type or record an answer first, or skip the question.")
    _get_open(db, followup_id)
    with db.write() as conn:
        conn.execute(
            "UPDATE followups SET answer = ?, status = 'answered', answered_at = ? WHERE id = ?",
            (text, now_iso(), followup_id),
        )
    return db.one("SELECT * FROM followups WHERE id = ?", (followup_id,))


def skip(db: Database, followup_id: int) -> dict:
    _get_open(db, followup_id)
    with db.write() as conn:
        conn.execute("UPDATE followups SET status = 'skipped' WHERE id = ?", (followup_id,))
    return db.one("SELECT * FROM followups WHERE id = ?", (followup_id,))


def finish(db: Database, entry_id: str) -> bool:
    """Skip whatever is left. True when there are answers to fold into the entry."""
    with db.write() as conn:
        conn.execute("UPDATE followups SET status = 'skipped' WHERE entry_id = ? AND status = 'open'", (entry_id,))
        row = conn.execute(
            "SELECT count(*) AS n FROM followups WHERE entry_id = ? AND status = 'answered'", (entry_id,)
        ).fetchone()
    return row["n"] > 0
