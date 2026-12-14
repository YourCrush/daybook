"""Phase 3: to-dos, follow-up questions, learning from edits, saved UI state."""

from __future__ import annotations

from conftest import run_pending, understanding, upload

from daybook.learn import substitutions


def filed_entry(client, state, wav_file, **overrides) -> str:
    state.fake_llm.responses["understanding"].append(understanding(**overrides))
    entry_id = upload(client, wav_file)
    run_pending(state)
    return entry_id


# ---- to-dos ---------------------------------------------------------------------


def test_todo_edit_notes_date_and_topic(client, state, wav_file):
    filed_entry(client, state, wav_file)
    todo = client.get("/api/todos").json()["open"][0]
    topic = state.db.one("SELECT id FROM topics WHERE name = 'Northwind'")["id"]
    r = client.patch(f"/api/todos/{todo['id']}", json={"notes": "Ask about the 9:30 slot", "due_date": "2026-12-18", "topic_id": topic})
    assert r.status_code == 200, r.text
    t = r.json()
    assert (t["notes"], t["due_date"], t["topic"]) == ("Ask about the 9:30 slot", "2026-12-18", "Northwind")
    # Clearing the date is an explicit null; leaving a field out keeps it.
    t = client.patch(f"/api/todos/{todo['id']}", json={"due_date": None}).json()
    assert t["due_date"] is None and t["notes"] == "Ask about the 9:30 slot"
    assert client.patch(f"/api/todos/{todo['id']}", json={"due_date": "next week"}).status_code == 422
    assert client.patch(f"/api/todos/{todo['id']}", json={"text": "  "}).status_code == 422


def test_todo_tick_off_and_done_list(client, state, wav_file):
    filed_entry(client, state, wav_file)
    todo = client.get("/api/todos").json()["open"][0]
    client.patch(f"/api/todos/{todo['id']}", json={"done": True})
    overview = client.get("/api/todos").json()
    assert overview["open"] == []
    assert overview["done"][0]["id"] == todo["id"] and overview["done"][0]["done_source"] == "ticked"


def test_add_and_delete_a_todo_by_hand(client):
    r = client.post("/api/todos", json={"text": "Renew passport", "notes": "Photos first", "due_date": "2027-01-10"})
    assert r.status_code == 200, r.text
    t = r.json()
    assert t["entry_id"] is None and t["notes"] == "Photos first"
    assert [x["text"] for x in client.get("/api/todos").json()["open"]] == ["Renew passport"]
    client.delete(f"/api/todos/{t['id']}")
    assert client.get("/api/todos").json()["open"] == []
    client.post(f"/api/todos/{t['id']}/restore")
    assert len(client.get("/api/todos").json()["open"]) == 1


def test_refiling_keeps_todos_you_edited(client, state, wav_file):
    entry_id = filed_entry(client, state, wav_file)
    todo = client.get("/api/todos").json()["open"][0]
    client.patch(f"/api/todos/{todo['id']}", json={"notes": "Their number is on the fridge"})
    # Re-filing returns a different to-do list; the edited one stays.
    state.fake_llm.responses["understanding"].append(
        understanding(todos=[{"text": "Book the eye exam", "due_date": None, "topic": None}])
    )
    client.post(f"/api/entries/{entry_id}/refile")
    run_pending(state)
    texts = sorted(t["text"] for t in client.get("/api/todos").json()["open"])
    assert texts == ["Book the eye exam", "Call the dentist about Thursday"]


def test_later_entry_suggests_a_todo_is_done(client, state, wav_file):
    filed_entry(client, state, wav_file)
    todo = client.get("/api/todos").json()["open"][0]
    later = filed_entry(
        client, state, wav_file, todos=[],
        finished_todos=[{"todo_id": todo["id"], "quote": "I called the dentist"}, {"todo_id": 999, "quote": "nope"}],
    )
    # The open to-do list is shown to Claude...
    assert f"{todo['id']} | Call the dentist about Thursday" in state.fake_llm.calls[-1]["user"]
    t = client.get("/api/todos").json()["open"][0]
    # ...but it's only a suggestion until you say yes.
    assert t["done_at"] is None and t["suggested_done_entry"] == later
    assert t["suggested_done_quote"] == "I called the dentist"
    t = client.post(f"/api/todos/{todo['id']}/suggestion", json={"accept": True}).json()
    assert t["done_at"] and t["done_source"] == "entry" and t["suggested_done_entry"] is None


def test_turning_down_a_done_suggestion(client, state, wav_file):
    filed_entry(client, state, wav_file)
    todo = client.get("/api/todos").json()["open"][0]
    filed_entry(client, state, wav_file, todos=[], finished_todos=[{"todo_id": todo["id"], "quote": "called them"}])
    t = client.post(f"/api/todos/{todo['id']}/suggestion", json={"accept": False}).json()
    assert t["done_at"] is None and t["suggested_done_entry"] is None


# ---- follow-up questions -------------------------------------------------------------

QUESTIONS = [
    {"question": "Did you pick a day for the dentist?", "about": "call the dentist"},
    {"question": "Did Priya reply?", "about": "sent it to Priya"},
    {"question": "Anything else on Northwind?", "about": "export checklist"},
    {"question": "A fourth question is never asked", "about": "Okay"},
]


def test_followups_are_asked_once_and_capped(client, state, wav_file):
    entry_id = filed_entry(client, state, wav_file, followups=QUESTIONS)
    assert "ask up to 3" in state.fake_llm.calls[-1]["user"]
    qs = client.get(f"/api/entries/{entry_id}").json()["followups"]
    assert [q["question"] for q in qs] == [q["question"] for q in QUESTIONS[:3]]
    assert qs[0]["start_s"] is not None
    today = client.get("/api/today").json()
    assert today["followups"][0]["entry_id"] == entry_id
    assert today["followups"][0]["first_question"] == QUESTIONS[0]["question"]


def test_answering_followups_refiles_with_the_answers(client, state, wav_file):
    entry_id = filed_entry(client, state, wav_file, followups=QUESTIONS[:2])
    q1, q2 = client.get(f"/api/entries/{entry_id}").json()["followups"]
    assert client.post(f"/api/followups/{q1['id']}", json={"answer": "  "}).status_code == 409
    client.post(f"/api/followups/{q1['id']}", json={"answer": "Friday at 9"})
    client.post(f"/api/followups/{q2['id']}", json={"skip": True})
    assert client.post(f"/api/followups/{q2['id']}", json={"answer": "late"}).status_code == 409

    # Finishing re-runs understanding with the answer, and asks nothing new.
    state.fake_llm.responses["understanding"].append(understanding(followups=QUESTIONS[2:3]))
    assert client.post(f"/api/entries/{entry_id}/followups/finish").json() == {"refiling": True}
    run_pending(state)
    user = state.fake_llm.calls[-1]["user"]
    assert "Q: Did you pick a day for the dentist?\nA: Friday at 9" in user
    assert "don't ask any" in user
    e = client.get(f"/api/entries/{entry_id}").json()
    assert e["status"] == "done" and len(e["followups"]) == 2
    assert client.get("/api/today").json()["followups"] == []
    note = next((state.paths.notes / "Entries").rglob("*.md")).read_text(encoding="utf-8")
    assert "## Follow-up questions" in note and "Friday at 9" in note


def test_finishing_without_answers_doesnt_refile(client, state, wav_file):
    entry_id = filed_entry(client, state, wav_file, followups=QUESTIONS[:1])
    assert client.post(f"/api/entries/{entry_id}/followups/finish").json() == {"refiling": False}
    assert client.get(f"/api/entries/{entry_id}").json()["followups"][0]["status"] == "skipped"


def test_followup_setting(client, state, wav_file):
    state.settings.update({"followups": "off"})
    entry_id = filed_entry(client, state, wav_file, followups=QUESTIONS[:1])
    assert client.get(f"/api/entries/{entry_id}").json()["followups"] == []
    # "long" skips this 3-second entry.
    state.settings.update({"followups": "long"})
    entry_id = filed_entry(client, state, wav_file, followups=QUESTIONS[:1])
    assert client.get(f"/api/entries/{entry_id}").json()["followups"] == []


# ---- learning from edits ----------------------------------------------------------------


def test_substitutions():
    assert substitutions("I sent the north wind export.", "I sent the Northwind export.") == [("north wind", "Northwind")]
    assert substitutions("call priya today", "Call Priya today.") == []  # case and punctuation only
    assert substitutions("a b c d e f", "totally different words that are long here") == []


def test_editing_a_transcript_offers_vocabulary(client, state, wav_file):
    entry_id = filed_entry(client, state, wav_file)
    seg = client.get(f"/api/entries/{entry_id}").json()["segments"][0]
    assert "north wind" in seg["text"]
    edited = seg["text"].replace("north wind", "Northwind")
    r = client.patch(f"/api/entries/{entry_id}", json={"segments": [{"idx": seg["idx"], "text": edited}]}).json()
    assert r["vocabulary_suggestions"] == [{"heard": "north wind", "corrected": "Northwind", "known_term": False}]

    word = client.post("/api/vocabulary/learn", json={"heard": "north wind", "corrected": "Northwind"}).json()
    assert word["term"] == "Northwind" and word["sounds_like"] == ["north wind"]
    client.post("/api/vocabulary/learn", json={"heard": "nor wind", "corrected": "northwind"})
    assert state.db.one("SELECT sounds_like FROM vocabulary")["sounds_like"] == ["north wind", "nor wind"]

    # Once learned, the same edit isn't offered again.
    again = client.patch(f"/api/entries/{entry_id}", json={"segments": [{"idx": seg["idx"], "text": seg["text"]}]}).json()
    assert again["vocabulary_suggestions"] == []  # reverting isn't a correction to learn
    r = client.patch(f"/api/entries/{entry_id}", json={"segments": [{"idx": seg["idx"], "text": edited}]}).json()
    assert r["vocabulary_suggestions"] == []


# ---- saved UI state -----------------------------------------------------------------


def test_graph_layout_is_saved_and_forgotten(client):
    assert client.get("/api/ui-state/graph_layout").json() == {"value": None}
    layout = {"1": [10, -20], "2": [40, 5]}
    client.put("/api/ui-state/graph_layout", json={"value": layout})
    assert client.get("/api/ui-state/graph_layout").json() == {"value": layout}
    client.delete("/api/ui-state/graph_layout")
    assert client.get("/api/ui-state/graph_layout").json() == {"value": None}
    assert client.get("/api/ui-state/anything_else").status_code == 404


# ---- mood ---------------------------------------------------------------------------


def test_mood_overview(client, state, wav_file):
    filed_entry(client, state, wav_file)
    filed_entry(client, state, wav_file, mood={"valence": 2, "label": "relieved and proud"})
    filed_entry(client, state, wav_file, mood={"valence": -1, "label": "tired"}, topics=[])
    m = client.get("/api/mood", params={"days": 28}).json()
    assert len(m["entries"]) == 3
    assert m["summary"].startswith("Mostly ") and "Lowest on" in m["summary"]
    # Northwind is in both good entries and not in the low one.
    assert m["better"][0]["name"] in {"Northwind", "Dentist", "Priya"} and m["better"][0]["count"] == 2
    assert {"tired", "relieved", "proud", "pleased"} <= {w["label"] for w in m["labels"]}


# ---- rollups ---------------------------------------------------------------------------


def rollup_out(**overrides):
    data = {
        "short": "A good week: the checklist went out.",
        "by_topic": [{"topic": "Northwind", "text": "Checklist sent to Priya."}],
        "mood_note": "Mostly pleased.",
        "going_forward": ["Call the dentist"],
    }
    return data | overrides


def test_write_and_rewrite_a_rollup(client, state, wav_file):
    from datetime import date

    filed_entry(client, state, wav_file)
    today = date.today().isoformat()
    state.fake_llm.responses["rollup"] = [rollup_out()]
    r = client.post("/api/rollups", json={"start": today, "end": today})
    assert r.status_code == 200, r.text
    r = r.json()
    assert r["kind"] == "custom" and r["content"]["short"].startswith("A good week")
    assert r["content"]["by_topic"][0]["topic_id"] is not None
    assert r["todos"]["new"] == 1 and r["todos"]["still_open"] == ["Call the dentist about Thursday"]
    assert r["mood_by_day"][0]["valence"] == 1 and len(r["entries"]) == 1
    assert "Northwind" in state.fake_llm.calls[-1]["user"]

    state.fake_llm.responses["rollup"] = [rollup_out(short="Rewritten.")]
    again = client.post(f"/api/rollups/{r['id']}/rewrite").json()
    assert again["content"]["short"] == "Rewritten."
    # The old version is in Trash, not deleted.
    assert [x["id"] for x in client.get("/api/rollups").json()] == [again["id"]]
    assert state.db.one("SELECT deleted_at FROM rollups WHERE id = ?", (r["id"],))["deleted_at"]

    assert client.post("/api/rollups", json={"start": "2020-01-01", "end": "2020-01-07"}).status_code == 422


def test_scheduled_rollups(client, state, wav_file):
    from datetime import date, datetime, timedelta

    from daybook.rollups import due_periods

    sunday_evening = datetime(2026, 12, 13, 20, 30)
    periods = due_periods(sunday_evening, {"weekly", "monthly", "daily"})
    assert ("weekly", date(2026, 12, 7), date(2026, 12, 13)) in periods
    assert ("monthly", date(2026, 11, 1), date(2026, 11, 30)) in periods
    assert ("daily", date(2026, 12, 12), date(2026, 12, 12)) in periods  # 9 PM not reached yet
    # Before 8 PM on Sunday, the finished week is the one before.
    assert ("weekly", date(2026, 11, 30), date(2026, 12, 6)) in due_periods(datetime(2026, 12, 13, 19), {"weekly"})

    entry_id = filed_entry(client, state, wav_file)
    day = state.db.one("SELECT local_date FROM entries WHERE id = ?", (entry_id,))["local_date"]
    state.settings.update({"rollups": {"daily": True, "weekly": False, "monthly": False}})
    now = datetime.fromisoformat(f"{day}T21:30:00")
    state.fake_llm.responses["rollup"] = [rollup_out()]
    assert len(state.rollups.run_due(now)) == 1
    assert state.rollups.run_due(now) == []  # already written
    # A period with no entries isn't written (and doesn't call Claude).
    calls = len(state.fake_llm.calls)
    assert state.rollups.run_due(now + timedelta(days=3)) == []
    assert len(state.fake_llm.calls) == calls


def test_rollups_are_off_until_turned_on_and_show_a_cost_first(client, state, wav_file):
    from datetime import date, datetime

    from daybook.config import Settings
    from daybook.rollups import quick_periods

    # Nothing is scheduled by default: every rollup is a billed request.
    assert Settings().rollups.model_dump() == {"daily": False, "weekly": False, "monthly": False}
    entry_id = filed_entry(client, state, wav_file)
    day = state.db.one("SELECT local_date FROM entries WHERE id = ?", (entry_id,))["local_date"]
    calls = len(state.fake_llm.calls)
    assert state.rollups.run_due(datetime.fromisoformat(f"{day}T23:00:00")) == []
    assert len(state.fake_llm.calls) == calls

    # Quick periods: finished weeks and months file as weekly or monthly.
    p = {x["key"]: x for x in quick_periods(date(2026, 12, 16))}  # a Wednesday
    assert (p["last_week"]["kind"], p["last_week"]["start"], p["last_week"]["end"]) == ("weekly", date(2026, 12, 7), date(2026, 12, 13))
    assert (p["this_week"]["start"], p["this_week"]["end"]) == (date(2026, 12, 14), date(2026, 12, 16))
    assert (p["last_month"]["kind"], p["last_month"]["start"], p["last_month"]["end"]) == ("monthly", date(2026, 11, 1), date(2026, 11, 30))
    assert p["this_month"]["start"] == date(2026, 12, 1)

    # The estimate counts entries and prices the request without calling Claude.
    est = client.get(f"/api/rollups/estimate?start={day}&end={day}").json()
    assert est["entries"] == 1 and 0 < est["low_usd"] < est["high_usd"] < 1
    assert client.get("/api/rollups/estimate?start=2020-01-01&end=2020-01-07").json()["entries"] == 0
    periods = client.get("/api/rollups/periods").json()
    assert [x["key"] for x in periods] == ["last_week", "this_week", "last_month", "this_month"]
    assert len(state.fake_llm.calls) == calls

    # Writing a finished week files it as weekly, so the schedule won't write it again.
    state.fake_llm.responses["rollup"] = [rollup_out()]
    r = client.post("/api/rollups", json={"kind": "weekly", "start": day, "end": day}).json()
    assert r["kind"] == "weekly"


# ---- tidy up --------------------------------------------------------------------------


def snapshot(state) -> dict:
    db = state.db
    return {
        "topics": db.all("SELECT id, name, parent_id, archived_at, merged_into FROM topics ORDER BY id"),
        "entry_topics": db.all("SELECT entry_id, topic_id, excerpt FROM entry_topics ORDER BY entry_id, topic_id"),
        "aliases": db.all("SELECT topic_id, alias FROM topic_aliases ORDER BY alias"),
        "links": db.all("SELECT a_id, b_id, kind, weight FROM topic_links ORDER BY a_id, b_id, kind"),
        "todos": db.all("SELECT id, topic_id FROM todos ORDER BY id"),
    }


def two_entries_with_duplicate_topics(client, state, wav_file) -> dict:
    filed_entry(client, state, wav_file)
    filed_entry(client, state, wav_file, topics=[
        {"name": "North Wind", "kind": "project", "existing_topic_id": None, "parent": None,
         "description": "Same client", "excerpt": "north wind export"},
        {"name": "Priya", "kind": "person", "existing_topic_id": None, "parent": None,
         "description": "Coworker", "excerpt": "sent it to Priya"},
    ], todos=[{"text": "Send North Wind the plan", "due_date": None, "topic": "North Wind"}])
    return {r["name"]: r["id"] for r in state.db.all("SELECT id, name FROM topics")}


def test_tidy_merge_and_undo(client, state, wav_file):
    ids = two_entries_with_duplicate_topics(client, state, wav_file)
    before = snapshot(state)
    state.fake_llm.responses["tidy_up"] = [{"changes": [
        {"action": "merge", "topic_ids": [ids["North Wind"]], "target_id": ids["Northwind"], "new_name": None,
         "reason": "Same client.", "sure": True},
        {"action": "rename", "topic_ids": [ids["Dentist"]], "target_id": None, "new_name": "Dental care",
         "reason": "Clearer.", "sure": True},
        {"action": "merge", "topic_ids": [999], "target_id": ids["Northwind"], "new_name": None, "reason": "x", "sure": True},
    ]}]
    r = client.post("/api/tidy/review").json()
    assert [p["text"] for p in r["proposals"]] == ["“North Wind” into Northwind", "“Dentist” to Dental care"]
    assert r["proposals"][0]["entries"] == 2

    r = client.post("/api/tidy/apply", json={"indexes": [0, 1]}).json()
    assert [x["summary"] for x in r["results"]] == [
        "Merged “North Wind” into Northwind, 2 entries", "Renamed “Dentist” to Dental care, 1 entry"]
    assert r["proposals"] == []
    names = [t["name"] for t in client.get("/api/topics").json()]
    assert "North Wind" not in names and "Dental care" in names
    nw = state.db.one("SELECT count(*) AS n FROM entry_topics WHERE topic_id = ?", (ids["Northwind"],))["n"]
    assert nw == 2
    assert state.db.one("SELECT topic_id FROM todos WHERE text LIKE 'Send North Wind%'")["topic_id"] == ids["Northwind"]

    # A later mention of the merged name lands in Northwind.
    later = filed_entry(client, state, wav_file, topics=[
        {"name": "North Wind", "kind": "project", "existing_topic_id": None, "parent": None,
         "description": "", "excerpt": "north wind"}])
    assert state.db.one("SELECT topic_id FROM entry_topics WHERE entry_id = ?", (later,))["topic_id"] == ids["Northwind"]
    client.delete(f"/api/entries/{later}")
    client.post("/api/trash/delete", json={"items": [{"kind": "entry", "id": later}], "confirm": True})

    # Undo both, newest first, and everything is as it was.
    for op in r["history"]:
        assert client.post(f"/api/operations/{op['id']}/undo").status_code == 200
    after = snapshot(state)
    for key in before:
        if key == "topics":
            continue
        assert after[key] == before[key], key
    assert [(t["name"], t["archived_at"], t["merged_into"]) for t in after["topics"]] == [
        (t["name"], t["archived_at"], t["merged_into"]) for t in before["topics"]]
    assert client.post(f"/api/operations/{r['history'][0]['id']}/undo").status_code == 409


def test_tidy_group_archive_and_undo(client, state, wav_file):
    ids = two_entries_with_duplicate_topics(client, state, wav_file)
    before = snapshot(state)
    state.fake_llm.responses["tidy_up"] = [{"changes": [
        {"action": "group", "topic_ids": [ids["Dentist"], ids["Priya"]], "target_id": None, "new_name": "Health and people",
         "reason": "Grouping.", "sure": False},
        {"action": "archive", "topic_ids": [ids["North Wind"]], "target_id": None, "new_name": None,
         "reason": "Once.", "sure": True},
    ]}]
    proposals = client.post("/api/tidy/review").json()["proposals"]
    assert proposals[0]["text"] == "“Dentist” and “Priya” under Health and people (a new topic)"
    assert proposals[0]["sure"] is False
    r = client.post("/api/tidy/apply", json={"indexes": [0, 1]}).json()
    parent = state.db.one("SELECT id FROM topics WHERE name = 'Health and people'")["id"]
    assert state.db.one("SELECT parent_id FROM topics WHERE id = ?", (ids["Priya"],))["parent_id"] == parent
    assert "North Wind" not in [t["name"] for t in client.get("/api/topics").json()]
    for op in r["history"]:
        client.post(f"/api/operations/{op['id']}/undo")
    after = snapshot(state)
    assert after["entry_topics"] == before["entry_topics"]
    assert [t for t in after["topics"] if t["id"] != parent] == before["topics"]
    # The parent Tidy up made is empty again, so it's hidden.
    assert state.db.one("SELECT archived_at FROM topics WHERE id = ?", (parent,))["archived_at"]


# ---- trash ------------------------------------------------------------------------------


def test_trash_restore_and_delete_forever(client, state, wav_file):
    entry_id = filed_entry(client, state, wav_file)
    audio = state.paths.root / state.db.one("SELECT audio_path FROM entries WHERE id = ?", (entry_id,))["audio_path"]
    todo = client.post("/api/todos", json={"text": "Water the plants"}).json()
    client.delete(f"/api/entries/{entry_id}")
    client.delete(f"/api/todos/{todo['id']}")
    t = client.get("/api/trash").json()
    assert [e["id"] for e in t["entries"]] == [entry_id]
    # Only to-dos you deleted are listed, not ones hidden with their entry.
    assert [x["id"] for x in t["todos"]] == [todo["id"]]

    client.post("/api/trash/restore", json={"kind": "todo", "id": todo["id"]})
    assert client.get("/api/trash").json()["todos"] == []

    assert client.post("/api/trash/empty", json={}).status_code == 400
    assert client.post("/api/trash/empty", json={"confirm": True}).json()["deleted"] == 1
    assert state.db.one("SELECT 1 FROM entries WHERE id = ?", (entry_id,)) is None
    assert state.db.one("SELECT count(*) AS n FROM entry_segments WHERE entry_id = ?", (entry_id,))["n"] == 0
    assert not audio.exists()
    # The to-do you restored, and everything not in Trash, is untouched.
    assert [x["text"] for x in client.get("/api/todos").json()["open"]] == ["Water the plants"]


def test_delete_forever_ignores_items_not_in_trash(client, state, wav_file):
    entry_id = filed_entry(client, state, wav_file)
    r = client.post("/api/trash/delete", json={"items": [{"kind": "entry", "id": entry_id}], "confirm": True}).json()
    assert r["deleted"] == 0
    assert state.db.one("SELECT 1 FROM entries WHERE id = ?", (entry_id,))
