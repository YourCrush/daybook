from __future__ import annotations

from datetime import datetime, timedelta

from conftest import TOKEN, run_pending, understanding, upload

from daybook.db import MIGRATIONS, Database
from daybook.processing import Correction, CorrectionResult, apply_corrections
from daybook.retention import expire_audio


def test_migrations_are_idempotent(tmp_path):
    db = Database(tmp_path / "x.db")
    Database(tmp_path / "x.db")  # second open must not re-run migrations
    assert db.one("PRAGMA user_version")["user_version"] == len(MIGRATIONS)


def test_apply_corrections_whole_words_only():
    text = "I sent the north wind file. Northwinds of change."
    out, applied = apply_corrections(
        text, [Correction(heard="north wind", corrected="Northwind", reason="vocab")]
    )
    assert out == "I sent the Northwind file. Northwinds of change."
    assert applied[0]["heard"] == "north wind"
    # A phrase that isn't present is not reported as applied.
    _, applied = apply_corrections(text, [Correction(heard="Al Vares", corrected="Alvarez", reason="")])
    assert applied == []


def test_upload_to_filed_entry(client, state, wav_file):
    entry_id = upload(client, wav_file)
    state.fake_llm.responses["understanding"].append(understanding())
    run_pending(state)

    e = client.get(f"/api/entries/{entry_id}").json()
    assert e["status"] == "done", e["error"]
    assert e["title"].startswith("Northwind")
    assert e["mood_valence"] == 1
    names = {t["name"] for t in e["topics"]}
    assert names == {"Northwind", "Dentist", "Priya"}
    assert e["todos"][0]["due_date"] == "2026-12-17"
    assert e["segments"] and e["segments"][0]["start_s"] is not None
    assert e["has_audio"]

    # "Work" was created as Northwind's parent.
    topics = {t["name"]: t for t in client.get("/api/topics").json()}
    assert topics["Northwind"]["parent"] == "Work"

    # The Markdown mirror has the entry and topic notes, linked both ways.
    notes = state.paths.notes
    entry_notes = list((notes / "Entries").rglob("*.md"))
    assert len(entry_notes) == 1
    assert "[[Northwind]]" in entry_notes[0].read_text(encoding="utf-8")
    assert "Part of [[Work]]" in (notes / "Topics" / "Northwind.md").read_text(encoding="utf-8")

    today = client.get("/api/today", params={"day": e["recorded_at"][:10]}).json()
    assert [x["id"] for x in today["entries"]] == [entry_id]
    assert today["open_todo_count"] == 1


def test_second_entry_reuses_topics_and_adds_alias(client, state, wav_file):
    first = upload(client, wav_file)
    state.fake_llm.responses["understanding"].append(understanding())
    run_pending(state)
    northwind_id = next(
        t["id"] for t in client.get(f"/api/entries/{first}").json()["topics"] if t["name"] == "Northwind"
    )

    second = upload(client, wav_file)
    state.fake_llm.responses["understanding"].append(
        understanding(
            title="Northwind cutover prep",
            todos=[],
            topics=[{"name": "Northwind project", "kind": "project", "existing_topic_id": northwind_id,
                     "parent": None, "description": "", "excerpt": "export"}],
        )
    )
    run_pending(state)

    # The topic index was sent to Claude for filing.
    last_system = state.fake_llm.calls[-1]["system"][1]["text"]
    assert f"{northwind_id} | Northwind | project" in last_system

    e = client.get(f"/api/entries/{second}").json()
    assert [t["id"] for t in e["topics"]] == [northwind_id]
    aliases = state.db.all("SELECT alias FROM topic_aliases WHERE topic_id = ?", (northwind_id,))
    assert [a["alias"] for a in aliases] == ["Northwind project"]
    assert len(client.get("/api/topics").json()) == 4  # no duplicate topic


def test_vocabulary_correction(client, state, wav_file):
    client.post("/api/vocabulary", json={"term": "Northwind", "sounds_like": ["north wind"], "note": "client"})
    entry_id = upload(client, wav_file)
    state.fake_llm.responses["correction"].append(
        CorrectionResult(corrections=[Correction(heard="north wind", corrected="Northwind", reason="vocab")])
    )
    state.fake_llm.responses["understanding"].append(understanding())
    run_pending(state)

    e = client.get(f"/api/entries/{entry_id}").json()
    assert "Northwind export checklist" in e["transcript"]
    assert "north wind" not in e["transcript"]
    assert e["corrections"] == [{"heard": "north wind", "corrected": "Northwind", "reason": "vocab"}]
    assert any("Northwind" in s["text"] for s in e["segments"])
    assert "Northwind (client)" in state.fake_llm.calls[0]["system"][1]["text"]


def test_waits_for_api_key_then_resumes(client, state, wav_file, api_key):
    api_key["key"] = None
    state.pipeline.llm = __import__("daybook.llm", fromlist=["LLM"]).LLM("https://api.anthropic.com")
    client.post("/api/vocabulary", json={"term": "Northwind"})
    entry_id = upload(client, wav_file)
    run_pending(state)
    e = client.get(f"/api/entries/{entry_id}").json()
    assert e["status"] == "needs_api_key"
    assert e["failed_stage"] == "correcting"
    assert client.get("/api/status").json()["waiting_for_key"] == 1

    # Saving a key re-queues the waiting entry.
    state.pipeline.llm = state.fake_llm
    r = client.put("/api/api-key", json={"key": "sk-ant-new-key-123456"})
    assert r.json()["resumed"] == 1
    state.fake_llm.responses["understanding"].append(understanding())
    run_pending(state)
    assert client.get(f"/api/entries/{entry_id}").json()["status"] == "done"


def test_failed_stage_can_be_retried(client, state, wav_file):
    entry_id = upload(client, wav_file)
    run_pending(state)  # no understanding queued -> the fake raises
    e = client.get(f"/api/entries/{entry_id}").json()
    assert e["status"] == "failed" and e["failed_stage"] == "understanding"
    assert e["transcript"]  # earlier stages are kept

    client.post(f"/api/entries/{entry_id}/retry")
    state.fake_llm.responses["understanding"].append(understanding())
    run_pending(state)
    assert client.get(f"/api/entries/{entry_id}").json()["status"] == "done"


def test_trash_and_restore(client, state, wav_file):
    entry_id = upload(client, wav_file)
    state.fake_llm.responses["understanding"].append(understanding())
    run_pending(state)
    day = client.get(f"/api/entries/{entry_id}").json()["recorded_at"][:10]

    client.delete(f"/api/entries/{entry_id}")
    assert client.get("/api/today", params={"day": day}).json()["entries"] == []
    assert state.db.one("SELECT id FROM entries WHERE id = ?", (entry_id,))  # still stored
    assert not list((state.paths.notes / "Entries").rglob("*.md"))

    client.post(f"/api/entries/{entry_id}/restore")
    assert len(client.get("/api/today", params={"day": day}).json()["entries"]) == 1
    assert list((state.paths.notes / "Entries").rglob("*.md"))


def test_edit_transcript_segment(client, state, wav_file):
    entry_id = upload(client, wav_file)
    state.fake_llm.responses["understanding"].append(understanding())
    run_pending(state)
    r = client.patch(f"/api/entries/{entry_id}", json={"segments": [{"idx": 0, "text": "Edited text."}]})
    assert r.json()["segments"][0]["text"] == "Edited text."
    assert r.json()["transcript"].startswith("Edited text.")


def test_audio_expiry_keeps_the_entry(client, state, wav_file):
    entry_id = upload(client, wav_file)
    audio = state.paths.root / state.db.one("SELECT audio_path FROM entries WHERE id = ?", (entry_id,))["audio_path"]
    assert audio.exists()
    assert expire_audio(state.db, state.paths) == 0
    assert expire_audio(state.db, state.paths, now=datetime.now().astimezone() + timedelta(days=61)) == 1
    assert not audio.exists()
    row = state.db.one("SELECT audio_deleted_at, id FROM entries WHERE id = ?", (entry_id,))
    assert row["audio_deleted_at"] and row["id"] == entry_id


def test_requests_need_token_and_local_host(client):
    assert client.get("/api/status").status_code == 200
    assert client.get("/api/status", headers={"X-Daybook-Token": "wrong"}).status_code == 401
    assert client.get("/api/status", headers={"Host": "evil.example"}).status_code == 403
    # A token in the URL only works for audio (see test_security.py).
    assert client.get(f"/api/status?token={TOKEN}", headers={"X-Daybook-Token": ""}).status_code == 401


def test_upload_rejects_unknown_files(client, tmp_path):
    bad = tmp_path / "notes.txt"
    bad.write_text("hello")
    with open(bad, "rb") as f:
        r = client.post("/api/entries/upload", files={"file": ("notes.txt", f, "text/plain")})
    assert r.status_code == 422


def test_mic_recording_is_compressed_and_kept(state, wav_file):
    from daybook.audio import decode_mono_16k
    from daybook.ingest import from_recording

    started = datetime(2026, 12, 11, 8, 12).astimezone()
    entry_id = from_recording(state.db, state.paths, wav_file, started, retention_days=60)
    row = state.db.one("SELECT * FROM entries WHERE id = ?", (entry_id,))
    audio = state.paths.root / row["audio_path"]
    assert audio.suffix == ".ogg" and audio.exists()
    assert abs(decode_mono_16k(audio).size / 16_000 - 3.0) < 0.1
    assert row["local_date"] == "2026-12-11" and row["source"] == "mic"
    assert not wav_file.exists()  # the temporary WAV is removed once saved
