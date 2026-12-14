"""Search, topics and chat."""

from __future__ import annotations

import sqlite3

from conftest import run_pending, understanding, upload

from daybook.db import MIGRATIONS, Database


def filed_entry(client, state, wav_file, **overrides) -> str:
    state.fake_llm.responses["understanding"].append(understanding(**overrides))
    entry_id = upload(client, wav_file)
    run_pending(state)
    return entry_id


def test_entry_is_indexed_after_processing(client, state, wav_file):
    entry_id = filed_entry(client, state, wav_file)
    e = state.db.one("SELECT indexed_at FROM entries WHERE id = ?", (entry_id,))
    assert e["indexed_at"]
    kinds = [r["kind"] for r in state.db.all("SELECT kind FROM chunks WHERE entry_id = ?", (entry_id,))]
    assert kinds[0] == "summary" and "transcript" in kinds


def test_search_by_word_points_at_the_line(client, state, wav_file):
    entry_id = filed_entry(client, state, wav_file)
    r = client.get("/api/search", params={"q": "dentist"}).json()
    hit = r["results"][0]
    assert hit["id"] == entry_id and hit["match"] == "word"
    assert hit["segment"] is not None and "\u0002dentist\u0003" in hit["snippet"]
    assert any(t["name"] == "Dentist" for t in r["topics"])


def test_search_by_meaning_and_exact_mode(client, state, wav_file):
    filed_entry(client, state, wav_file)
    # "teeth" never appears, but the fake embedder treats it like "dentist".
    meaning = client.get("/api/search", params={"q": "teeth"}).json()["results"]
    assert meaning and meaning[0]["match"] == "meaning"
    exact = client.get("/api/search", params={"q": "teeth", "exact": True}).json()["results"]
    assert exact == []


def test_any_word_matches_unless_exact(client, state, wav_file):
    filed_entry(client, state, wav_file)
    # "felt" isn't said, but "dentist" is: any meaningful word is enough...
    assert client.get("/api/search", params={"q": "felt about the dentist"}).json()["results"]
    # A line with more of the words ranks first.
    hit = client.get("/api/search", params={"q": "call dentist"}).json()["results"][0]
    assert "\u0002call\u0003" in hit["snippet"] and "\u0002dentist\u0003" in hit["snippet"]
    # ...while exact mode wants every word.
    assert client.get("/api/search", params={"q": "felt dentist", "exact": True}).json()["results"] == []


def test_search_warm_up(client):
    assert client.post("/api/search/warm").json() == {"ok": True}


def test_search_filters(client, state, wav_file):
    filed_entry(client, state, wav_file)
    assert client.get("/api/search", params={"q": "dentist", "mood": "low"}).json()["results"] == []
    assert client.get("/api/search", params={"q": "dentist", "mood": "high"}).json()["results"]
    work = state.db.one("SELECT id FROM topics WHERE name = 'Work'")["id"]
    # Filtering by a parent topic includes entries filed under its sub-topics.
    assert client.get("/api/search", params={"q": "dentist", "topic_id": work}).json()["results"]
    assert client.get("/api/search", params={"q": "dentist", "has_todos": True}).json()["results"]


def test_edited_transcript_is_reindexed(client, state, wav_file):
    entry_id = filed_entry(client, state, wav_file)
    client.patch(f"/api/entries/{entry_id}", json={"segments": [{"idx": 0, "text": "Zanzibar holiday plans."}]})
    run_pending(state)
    assert client.get("/api/search", params={"q": "zanzibar"}).json()["results"][0]["id"] == entry_id


def test_trashed_entries_leave_search(client, state, wav_file):
    entry_id = filed_entry(client, state, wav_file)
    client.delete(f"/api/entries/{entry_id}")
    assert client.get("/api/search", params={"q": "dentist"}).json()["results"] == []
    client.post(f"/api/entries/{entry_id}/restore")
    assert client.get("/api/search", params={"q": "dentist"}).json()["results"]


def test_migration_indexes_existing_segments(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript(MIGRATIONS[0])
    conn.execute(
        "INSERT INTO entries(id, created_at, recorded_at, local_date, source, status, updated_at)"
        " VALUES ('e1', 'x', '2026-12-01T09:00:00', '2026-12-01', 'mic', 'done', 'x')"
    )
    conn.execute("INSERT INTO entry_segments(entry_id, idx, text) VALUES ('e1', 0, 'The garage door is stuck.')")
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    conn.close()
    db = Database(path)
    db.migrate()
    rows = db.all("SELECT rowid FROM segments_fts WHERE segments_fts MATCH 'garage'")
    assert len(rows) == 1


# ---- topics -------------------------------------------------------------------


def topic_id(state, name: str) -> int:
    return state.db.one("SELECT id FROM topics WHERE name = ?", (name,))["id"]


def test_topic_detail_and_graph(client, state, wav_file):
    entry_id = filed_entry(client, state, wav_file)
    t = client.get(f"/api/topics/{topic_id(state, 'Northwind')}").json()
    assert [a["name"] for a in t["breadcrumb"]] == ["Work"]
    assert t["entry_count"] == 1 and t["mentions"][0]["entry_id"] == entry_id
    assert {r["name"] for r in t["related"]} >= {"Dentist", "Priya"}
    assert t["summary_stale"] is False  # one mention: nothing to summarize yet
    # A parent topic covers what's filed beneath it.
    work = client.get(f"/api/topics/{topic_id(state, 'Work')}").json()
    assert work["entry_count"] == 1 and work["mentions"][0]["via"] == "Northwind"
    assert work["children"][0]["entry_count"] == 1

    g = client.get("/api/topics/graph").json()
    names = {n["name"] for n in g["nodes"]}
    assert {"Work", "Northwind", "Dentist", "Priya"} <= names
    assert any(e["kind"] == "parent" for e in g["edges"])
    assert any(e["kind"] == "cooccur" for e in g["edges"])


def test_rename_keeps_old_name_as_alias_and_rewrites_notes(client, state, wav_file):
    filed_entry(client, state, wav_file)
    nw = topic_id(state, "Northwind")
    r = client.patch(f"/api/topics/{nw}", json={"name": "Northwind Traders"})
    assert r.status_code == 200 and "Northwind" in r.json()["aliases"]
    notes = state.paths.notes
    assert (notes / "Topics" / "Northwind Traders.md").exists()
    assert not (notes / "Topics" / "Northwind.md").exists()
    entry_note = next((notes / "Entries").rglob("*.md")).read_text(encoding="utf-8")
    assert "[[Northwind Traders]]" in entry_note
    # Another topic can't take the name (or an alias) of an existing one.
    clash = client.patch(f"/api/topics/{topic_id(state, 'Dentist')}", json={"name": "northwind"})
    assert clash.status_code == 422


def test_move_under_rejects_cycles(client, state, wav_file):
    filed_entry(client, state, wav_file)
    work, nw = topic_id(state, "Work"), topic_id(state, "Northwind")
    assert client.patch(f"/api/topics/{work}", json={"parent_id": nw}).status_code == 422
    moved = client.patch(f"/api/topics/{nw}", json={"parent_id": None}).json()
    assert moved["breadcrumb"] == []


def test_topic_summary(client, state, wav_file):
    filed_entry(client, state, wav_file)
    filed_entry(client, state, wav_file)
    nw = topic_id(state, "Northwind")
    assert client.get(f"/api/topics/{nw}").json()["summary_stale"] is True
    state.fake_llm.responses["topic_summary"] = [{"summary": "The Northwind export is on track."}]
    t = client.post(f"/api/topics/{nw}/summary").json()
    assert t["summary"] == "The Northwind export is on track." and t["summary_stale"] is False
    call = state.fake_llm.calls[-1]
    assert call["task"] == "topic_summary" and "export checklist" in call["user"]


# ---- chat ---------------------------------------------------------------------


def test_chat_cites_the_line_it_used(client, state, wav_file):
    entry_id = filed_entry(client, state, wav_file)
    fake = state.fake_llm

    def answer(messages):
        # Claude sees the search results as citable passages from the entry.
        results = messages[-1]["content"][0]["content"]
        passage = next(b for b in results if b["type"] == "search_result")
        assert passage["source"].startswith(f"entry:{entry_id}:")
        line = next(i for i, b in enumerate(passage["content"]) if "dentist" in b["text"])
        return {
            "stop_reason": "end_turn",
            "content": [
                {"type": "text", "text": "You still need to call the dentist.", "citations": [{
                    "type": "search_result_location", "source": passage["source"], "title": passage["title"],
                    "search_result_index": 0, "start_block_index": line, "end_block_index": line + 1,
                    "cited_text": passage["content"][line]["text"],
                }]},
            ],
        }

    fake.turns = [
        {"stop_reason": "tool_use", "content": [
            {"type": "thinking", "thinking": "", "signature": "sig"},
            {"type": "tool_use", "id": "tu_1", "name": "search_notes", "input": {"query": "dentist"}},
        ]},
        answer,
    ]
    chat_id = state.chat.ask(None, "What do I still need to do about the dentist?", background=False)["chat_id"]
    c = client.get(f"/api/chats/{chat_id}").json()
    reply = c["messages"][-1]
    assert reply["status"] == "done", reply["error"]
    cite = reply["display"]["blocks"][0]["citations"][0]
    assert cite["entry_id"] == entry_id
    seg = state.db.one(
        "SELECT text FROM entry_segments WHERE entry_id = ? AND idx = ?", (entry_id, cite["segment"])
    )
    assert "dentist" in seg["text"]
    assert reply["display"]["steps"] == ["Searching your notes for “dentist”"]

    # A follow-up resends the whole first turn unchanged (thinking and tool rounds included).
    fake.turns = [{"stop_reason": "end_turn", "content": [{"type": "text", "text": "Thursday."}]}]
    state.chat.ask(chat_id, "When?", background=False)
    sent = fake.calls[-1]["messages"]
    assert [m["role"] for m in sent] == ["user", "assistant", "user", "assistant", "user"]
    assert sent[1]["content"][0]["type"] == "thinking"


def test_chat_failure_is_shown_and_left_out_of_history(client, state, wav_file):
    filed_entry(client, state, wav_file)
    state.fake_llm.turns = [{"stop_reason": "refusal", "content": []}]
    chat_id = state.chat.ask(None, "First question", background=False)["chat_id"]
    reply = client.get(f"/api/chats/{chat_id}").json()["messages"][-1]
    assert reply["status"] == "failed" and "declined" in reply["error"]
    state.fake_llm.turns = [{"stop_reason": "end_turn", "content": [{"type": "text", "text": "Hi."}]}]
    state.chat.ask(chat_id, "Second question", background=False)
    sent = state.fake_llm.calls[-1]["messages"]
    assert len(sent) == 1 and sent[0]["content"][0]["text"] == "Second question"


def test_chat_list_pin_and_trash(client, state):
    state.fake_llm.turns = [{"stop_reason": "end_turn", "content": [{"type": "text", "text": "Hello."}]}]
    chat_id = state.chat.ask(None, "Hello there", background=False)["chat_id"]
    assert client.patch(f"/api/chats/{chat_id}", json={"pinned": True}).json()["pinned"] == 1
    assert client.get("/api/chats").json()[0]["title"] == "Hello there"
    client.delete(f"/api/chats/{chat_id}")
    assert client.get("/api/chats").json() == []
    client.post(f"/api/chats/{chat_id}/restore")
    assert len(client.get("/api/chats").json()) == 1
