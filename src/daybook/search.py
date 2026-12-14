"""Search: exact words (SQLite FTS5 over transcript lines) plus similar meaning
(local embeddings over short passages), merged into one ranked list of entries.

Each result says how it matched ("word" or "meaning") and which transcript line
to open, so the UI and chat citations can jump straight to it.
"""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np

from .db import Database, now_iso
from .embeddings import Embedder

log = logging.getLogger(__name__)

CHUNK_CHARS = 600  # target passage length for meaning search
HL_START, HL_END = "\u0002", "\u0003"  # highlight markers in snippets


# ---- indexing ---------------------------------------------------------------


def build_chunks(entry: dict, segments: list[dict]) -> list[dict]:
    """The passages embedded for one entry: its summary, then runs of transcript lines."""
    chunks: list[dict] = []
    if entry.get("title") or entry.get("summary"):
        points = "\n".join(f"- {p}" for p in entry.get("key_points") or [])
        text = "\n".join(x for x in (entry.get("title"), entry.get("summary"), points) if x)
        chunks.append({"kind": "summary", "seg_start": None, "seg_end": None, "text": text})
    run: list[dict] = []
    for seg in segments:
        run.append(seg)
        if sum(len(s["text"]) for s in run) >= CHUNK_CHARS:
            chunks.append(_run_chunk(run))
            run = run[-1:]  # overlap one line so no passage is cut off from its context
    if run and (not chunks or chunks[-1].get("seg_end") != run[-1]["idx"]):
        chunks.append(_run_chunk(run))
    return chunks


def _run_chunk(run: list[dict]) -> dict:
    return {
        "kind": "transcript",
        "seg_start": run[0]["idx"],
        "seg_end": run[-1]["idx"],
        "text": " ".join(s["text"] for s in run),
    }


class VectorIndex:
    """All passage vectors in memory (a few MB even after years of entries)."""

    def __init__(self, db: Database):
        self.db = db
        self._lock = threading.Lock()
        self._matrix: np.ndarray | None = None
        self._rows: list[dict] = []
        self._model: str | None = None

    def invalidate(self) -> None:
        with self._lock:
            self._matrix = None

    def load(self, model: str) -> tuple[np.ndarray, list[dict]]:
        with self._lock:
            if self._matrix is None or self._model != model:
                rows = self.db.all(
                    "SELECT c.id, c.entry_id, c.kind, c.seg_start, c.seg_end, c.text, c.embedding"
                    " FROM chunks c JOIN entries e ON e.id = c.entry_id"
                    " WHERE c.model = ? AND e.deleted_at IS NULL",
                    (model,),
                )
                vectors = [np.frombuffer(r.pop("embedding"), dtype=np.float32) for r in rows]
                self._matrix = np.stack(vectors) if vectors else np.zeros((0, 1), np.float32)
                self._rows = rows
                self._model = model
            return self._matrix, self._rows


def index_entry(db: Database, embedder: Embedder, vectors: VectorIndex, entry_id: str) -> int:
    entry = db.one("SELECT id, title, summary, key_points FROM entries WHERE id = ?", (entry_id,))
    segments = db.all(
        "SELECT idx, text FROM entry_segments WHERE entry_id = ? ORDER BY idx", (entry_id,)
    )
    chunks = build_chunks(entry, segments)
    embeddings = embedder.embed_documents([c["text"] for c in chunks]) if chunks else []
    with db.write() as conn:
        conn.execute("DELETE FROM chunks WHERE entry_id = ?", (entry_id,))
        for c, v in zip(chunks, embeddings, strict=True):
            conn.execute(
                "INSERT INTO chunks(entry_id, kind, seg_start, seg_end, text, model, embedding)"
                " VALUES (?,?,?,?,?,?,?)",
                (entry_id, c["kind"], c["seg_start"], c["seg_end"], c["text"], embedder.name,
                 np.asarray(v, np.float32).tobytes()),
            )
        conn.execute("UPDATE entries SET indexed_at = ? WHERE id = ?", (now_iso(), entry_id))
    vectors.invalidate()
    return len(chunks)


# ---- searching --------------------------------------------------------------


@dataclass
class Filters:
    days: int | None = None          # only entries from the last N days
    since: str | None = None         # ISO date, inclusive
    until: str | None = None         # ISO date, inclusive
    topic_id: int | None = None      # this topic or any topic under it
    mood: str | None = None          # "low" | "neutral" | "high"
    has_todos: bool = False


def query_terms(query: str) -> list[str]:
    return [t for t in re.findall(r"\w+", query.lower()) if len(t) > 1 or t.isdigit()]


# Words too common to find anything on their own when any word may match.
STOPWORDS = set(
    ["a", "an", "and", "are", "as", "at", "be", "but", "by", "did", "do", "does", "for", "from", "had", "has", "have", "how", "i", "i'm", "in", "is", "it", "its", "me", "my", "of", "on", "or", "so", "than", "that", "the", "their", "them", "then", "there", "they", "this", "to", "was", "we", "were", "what", "when", "where", "which", "who", "why", "will", "with", "you", "your", "about", "been", "can", "could", "would", "should", "into", "just", "like", "over", "some"]
)


def content_terms(terms: list[str]) -> list[str]:
    return [t for t in terms if t not in STOPWORDS] or terms


def _first_per_entry(hits: list[dict]) -> list[dict]:
    seen: set[str] = set()
    out = []
    for h in hits:
        if h["entry_id"] not in seen:
            seen.add(h["entry_id"])
            out.append(h)
    return out


def fts_query(terms: list[str], any_term: bool = False) -> str:
    """Every term must match, or (any_term) any meaningful one; quoted so user
    text can never be read as FTS5 syntax."""
    if any_term:
        terms = content_terms(terms)
        return " OR ".join(f'"{t}"' for t in terms)
    return " ".join(f'"{t}"' for t in terms)


def allowed_entries(db: Database, f: Filters) -> set[str] | None:
    """Entry ids passing the filters, or None when nothing filters."""
    where, params = ["e.deleted_at IS NULL"], []
    if f.days:
        where.append("e.local_date >= ?")
        params.append((date.today() - timedelta(days=f.days)).isoformat())
    if f.since:
        where.append("e.local_date >= ?")
        params.append(f.since)
    if f.until:
        where.append("e.local_date <= ?")
        params.append(f.until)
    if f.mood == "low":
        where.append("e.mood_valence < 0")
    elif f.mood == "neutral":
        where.append("e.mood_valence = 0")
    elif f.mood == "high":
        where.append("e.mood_valence > 0")
    if f.has_todos:
        where.append("EXISTS (SELECT 1 FROM todos t WHERE t.entry_id = e.id AND t.deleted_at IS NULL)")
    if f.topic_id is not None:
        where.append(
            "e.id IN (SELECT et.entry_id FROM entry_topics et WHERE et.topic_id IN ("
            " WITH RECURSIVE sub(id) AS (SELECT ? UNION SELECT t.id FROM topics t JOIN sub ON t.parent_id = sub.id)"
            " SELECT id FROM sub))"
        )
        params.append(f.topic_id)
    if len(where) == 1:
        return None
    return {r["id"] for r in db.all(f"SELECT e.id FROM entries e WHERE {' AND '.join(where)}", tuple(params))}


def word_hits(
    db: Database, terms: list[str], allowed: set[str] | None, limit: int = 200, any_term: bool = False
) -> list[dict]:
    """Transcript lines containing every term (stemmed), or any of them, best first."""
    if not terms:
        return []
    rows = db.all(
        f"""SELECT s.entry_id, s.idx, s.start_s,
                   highlight(segments_fts, 0, '{HL_START}', '{HL_END}') AS snippet,
                   bm25(segments_fts) AS rank
            FROM segments_fts JOIN entry_segments s ON s.rowid = segments_fts.rowid
            JOIN entries e ON e.id = s.entry_id
            WHERE segments_fts MATCH ? AND e.deleted_at IS NULL
            ORDER BY rank LIMIT ?""",
        (fts_query(terms, any_term), limit),
    )
    # Titles and summaries count too (an entry titled "Dentist" matches "dentist").
    rows += [
        r | {"idx": None, "start_s": None}
        for r in db.all(
            f"""SELECT e.id AS entry_id, highlight(entries_fts, 1, '{HL_START}', '{HL_END}') AS snippet,
                       bm25(entries_fts, 2.0, 1.0, 0.0) AS rank
                FROM entries_fts JOIN entries e ON e.rowid = entries_fts.rowid
                WHERE entries_fts MATCH ? AND e.deleted_at IS NULL ORDER BY rank LIMIT ?""",
            ("{title summary} : (" + fts_query(terms, any_term) + ")", limit),
        )
    ]
    rows = [r for r in rows if allowed is None or r["entry_id"] in allowed]
    # Lines that match more of the words come first, then by relevance.
    pattern = re.compile(f"{HL_START}([^{HL_END}]*){HL_END}")
    for r in rows:
        r["matched"] = len({m.lower() for m in pattern.findall(r["snippet"] or "")})
    rows.sort(key=lambda r: (-r["matched"], r["rank"], r["idx"] is None))
    return rows


def meaning_hits(
    embedder: Embedder, vectors: VectorIndex, query: str, allowed: set[str] | None, limit: int = 50
) -> list[dict]:
    matrix, rows = vectors.load(embedder.name)
    if not rows:
        return []
    scores = matrix @ embedder.embed_query(query)
    order = np.argsort(-scores)
    best = float(scores[order[0]])
    hits = []
    for i in order[: limit * 3]:
        score = float(scores[i])
        # Below the model's floor it isn't "similar meaning"; it must also be near the best match.
        if score < embedder.min_score or score < best - embedder.score_window:
            break
        row = rows[i]
        if allowed is not None and row["entry_id"] not in allowed:
            continue
        hits.append(row | {"score": score})
        if len(hits) >= limit:
            break
    return hits


def search(
    db: Database,
    embedder: Embedder | None,
    vectors: VectorIndex | None,
    query: str,
    *,
    exact: bool = False,
    filters: Filters | None = None,
    limit: int = 30,
) -> dict:
    """Ranked entries for a query. Each result carries its best snippet and how it matched."""
    filters = filters or Filters()
    terms = query_terms(query)
    allowed = allowed_entries(db, filters)
    if not terms:
        return {"query": query, "terms": [], "results": [], "topics": []}

    # Exact mode wants every word; otherwise any word counts and more matches rank higher.
    words = word_hits(db, terms, allowed, any_term=not exact)
    meanings: list[dict] = []
    if not exact and embedder is not None and vectors is not None:
        try:
            meanings = meaning_hits(embedder, vectors, query, allowed)
        except Exception:
            log.exception("Meaning search failed; showing word matches only")

    # Merge per entry with reciprocal-rank fusion: an entry found both ways ranks
    # highest. Each entry counts once per list, at its best hit.
    best: dict[str, dict] = {}
    for hit in words:
        b = best.setdefault(hit["entry_id"], {"score": 0.0, "word": None, "meaning": None, "all": False})
        if b["word"] is None:
            b["score"] += 1 / (60 + sum(1 for x in best.values() if x["word"] is not None))
            b["word"] = hit
        elif b["word"]["idx"] is None and hit["idx"] is not None and hit["matched"] >= b["word"]["matched"]:
            b["word"] = hit  # prefer pointing at a transcript line over the title
        b["all"] = b["all"] or hit["matched"] >= len(content_terms(terms))
    for rank, hit in enumerate(_first_per_entry(meanings)):
        b = best.setdefault(hit["entry_id"], {"score": 0.0, "word": None, "meaning": None, "all": False})
        b["score"] += 1 / (60 + rank)
        b["meaning"] = hit

    # Entries that contain every word you typed come first.
    ranked = sorted(best.items(), key=lambda kv: (not kv[1]["all"], -kv[1]["score"]))[:limit]
    results = [_result(db, entry_id, b) for entry_id, b in ranked]
    return {
        "query": query,
        "terms": terms,
        "results": [r for r in results if r],
        "topics": matching_topics(db, terms),
    }


def _result(db: Database, entry_id: str, b: dict) -> dict | None:
    e = db.one(
        "SELECT id, title, recorded_at, mood_valence, mood_label, original_filename FROM entries WHERE id = ?",
        (entry_id,),
    )
    if e is None:
        return None
    if b["word"]:
        hit, match = b["word"], "word"
        snippet, seg = hit["snippet"], hit["idx"]
        start_s = hit["start_s"]
    else:
        hit, match = b["meaning"], "meaning"
        seg = hit["seg_start"]
        snippet = hit["text"] if hit["kind"] == "summary" else _best_line(db, entry_id, hit)
        start_s = None
        if seg is not None:
            row = db.one(
                "SELECT start_s FROM entry_segments WHERE entry_id = ? AND idx = ?", (entry_id, seg)
            )
            start_s = row["start_s"] if row else None
    topics = db.all(
        "SELECT t.id, t.name, t.kind FROM entry_topics et JOIN topics t ON t.id = et.topic_id"
        " WHERE et.entry_id = ? AND t.deleted_at IS NULL ORDER BY t.kind = 'person', t.name LIMIT 4",
        (entry_id,),
    )
    return e | {
        "match": match,
        "snippet": _trim(snippet),
        "segment": seg,
        "start_s": start_s,
        "topics": topics,
    }


def _best_line(db: Database, entry_id: str, chunk: dict) -> str:
    rows = db.all(
        "SELECT text FROM entry_segments WHERE entry_id = ? AND idx BETWEEN ? AND ? ORDER BY idx",
        (entry_id, chunk["seg_start"], chunk["seg_end"]),
    )
    return " ".join(r["text"] for r in rows) or chunk["text"]


def _trim(text: str, limit: int = 280) -> str:
    """Shorten around the first highlight so the matched words stay visible."""
    if len(text) <= limit:
        return text
    at = text.find(HL_START)
    start = max(0, (at if at >= 0 else 0) - limit // 3)
    piece = text[start : start + limit]
    # Never cut a highlight marker pair in half.
    if piece.count(HL_START) > piece.count(HL_END):
        piece += HL_END
    return ("…" if start else "") + piece.strip() + ("…" if start + limit < len(text) else "")


def matching_topics(db: Database, terms: list[str], limit: int = 5) -> list[dict]:
    if not terms:
        return []
    clauses = " OR ".join(["t.name LIKE ? OR a.alias LIKE ?"] * len(terms))
    params: list[str] = []
    for t in terms:
        params += [f"%{t}%", f"%{t}%"]
    return db.all(
        f"""SELECT DISTINCT t.id, t.name, t.kind,
                   (SELECT count(*) FROM entry_topics et JOIN entries e ON e.id = et.entry_id
                     WHERE et.topic_id = t.id AND e.deleted_at IS NULL) AS entry_count
            FROM topics t LEFT JOIN topic_aliases a ON a.topic_id = t.id
            WHERE t.deleted_at IS NULL AND ({clauses})
            ORDER BY entry_count DESC LIMIT {int(limit)}""",
        tuple(params),
    )
