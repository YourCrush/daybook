"""Fill a data folder with a made-up journal, for screenshots and trying the UI.

    uv run python scripts/demo_data.py C:\\path\\to\\demo-folder
    $env:DAYBOOK_DATA_DIR = 'C:\\path\\to\\demo-folder'; uv run daybook --browser

Everything here is invented. The folder's settings point Claude at an address
that doesn't answer, so nothing in the demo calls the API or costs anything.
Refuses to touch a folder that already has a journal in it.
"""

from __future__ import annotations

import json
import math
import random
import struct
import sys
import wave
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from daybook import backup, tidy  # noqa: E402
from daybook.config import Paths  # noqa: E402
from daybook.db import Database, to_json  # noqa: E402
from daybook.processing import Understanding, file_entry  # noqa: E402


def topic(name, kind, parent, description, excerpt):
    return dict(name=name, kind=kind, existing_topic_id=None, parent=parent, description=description, excerpt=excerpt)


def todo(text, due=None, topic_name=None):
    return dict(text=text, due_date=due, topic=topic_name)


WORK = "Work"
NW = "Northwind migration"

# (days ago, hour, transcript lines, understanding). Due dates are days from today.
ENTRIES = [
    (47, 21, [
        "Okay, first one of these. Testing whether talking works better than typing for me.",
        "Big news at work today: we're finally moving Northwind off the old billing system.",
        "Priya is leading it and asked me to own the data export side.",
        "It's a lot, but honestly I'm excited. It's the first project in a while that feels like it matters.",
        "First thing is a cutover plan, something I can show her by next week.",
    ], dict(title="Kickoff for the Northwind migration",
            summary="Northwind is moving off the old billing system. Priya leads it and asked you to own the data export, starting with a cutover plan.",
            key_points=["You own the data export", "Cutover plan due next week"], mood=dict(valence=1, label="Hopeful"),
            todos=[todo("Draft the Northwind cutover plan", None, NW)],
            topics=[topic(WORK, "topic", None, "Your job.", "Big news at work today"),
                    topic(NW, "project", WORK, "Moving Northwind off the old billing system; you own the data export.", "moving Northwind off the old billing system"),
                    topic("Priya", "person", None, "Colleague leading the Northwind migration.", "Priya is leading it")],
            people=["Priya"])),
    (45, 7, [
        "Went for a run this morning, first one in about a month.",
        "Just the loop around the reservoir, maybe three miles.",
        "My lungs were not happy for the first mile, then it got good.",
        "I'd like to get back to running a few mornings a week before it gets properly cold.",
    ], dict(title="First run in a month", summary="A three-mile loop around the reservoir, the first run in a month. You want to run a few mornings a week.",
            key_points=["Three miles", "A few mornings a week"], mood=dict(valence=1, label="Proud"), todos=[],
            topics=[topic("Health", "topic", None, "Exercise, sleep and appointments.", "first one in about a month"),
                    topic("Morning runs", "topic", "Health", "Running before work.", "Went for a run this morning")],
            people=[])),
    (43, 20, [
        "Small win: the kitchen faucet is fixed.",
        "It was just the cartridge. Twelve dollars and a YouTube video.",
        "I've been putting that off since August.",
    ], dict(title="Kitchen faucet finally fixed", summary="The dripping kitchen faucet needed a $12 cartridge, fixed after months of putting it off.",
            key_points=["New cartridge"], mood=dict(valence=1, label="Relieved"), todos=[],
            topics=[topic("Home", "topic", None, "The house and yard.", "kitchen faucet"),
                    topic("Kitchen faucet", "topic", "Home", "The faucet that dripped.", "the kitchen faucet is fixed")],
            people=[])),
    (41, 22, [
        "Didn't sleep much last night. Woke up at three and just lay there thinking about the export.",
        "I think it's the coffee after lunch. I keep saying I'll stop that.",
        "Dragged through the whole day.",
    ], dict(title="Rough night", summary="Awake at 3 a.m. thinking about the export; you suspect the afternoon coffee.",
            key_points=["No coffee after lunch"], mood=dict(valence=-1, label="Groggy"),
            todos=[], topics=[topic("Sleep", "topic", "Health", "How you're sleeping.", "Didn't sleep much last night")], people=[])),
    (38, 18, [
        "Book club picked the next one: The Overstory. Dana's choice.",
        "It's long, so I need to actually start this week.",
        "We're meeting at Dana's place again, which I like better than the café.",
    ], dict(title="Book club picked The Overstory", summary="Dana chose The Overstory for book club. It's long, so you plan to start this week.",
            key_points=["The Overstory"], mood=dict(valence=1, label="Looking forward"),
            todos=[todo("Read the first six chapters of The Overstory", None, "Book club")],
            topics=[topic("Book club", "topic", None, "Monthly book club.", "Book club picked the next one"),
                    topic("Dana", "person", None, "Friend who hosts book club.", "Dana's choice")],
            people=["Dana"])),
    (35, 21, [
        "Quick one before bed.",
        "The quarterly planning doc for work is finally drafted.",
        "Priya wants the Northwind numbers in it by Friday.",
        "Tired, but it's moving.",
    ], dict(title="Planning doc drafted", summary="The quarterly planning document is drafted; Priya wants the Northwind numbers added by Friday.",
            key_points=["Numbers due Friday"], mood=dict(valence=0, label="Tired"),
            todos=[todo("Add Northwind numbers to the planning doc", None, "Quarterly planning")],
            topics=[topic("Quarterly planning", "project", WORK, "Planning the next quarter at work.", "quarterly planning doc"),
                    topic(NW, "project", WORK, "", "Northwind numbers"),
                    topic("Priya", "person", None, "", "Priya wants")],
            people=["Priya"])),
    (33, 7, [
        "Ran in the cold this morning and it was amazing.",
        "Everything was frosted and nobody was out.",
        "Four miles, felt easy. Running is officially a habit again.",
    ], dict(title="Running in the frost", summary="Four easy miles on a frosty morning; running feels like a habit again.",
            key_points=["Four miles"], mood=dict(valence=2, label="Energized"), todos=[],
            topics=[topic("Running", "topic", "Health", "Your runs.", "Ran in the cold this morning")], people=[])),
    (31, 19, [
        "The garage door is stuck again.",
        "It makes this grinding noise about halfway up and then just stops.",
        "I should call someone before it gets properly cold.",
        "Sam next door said his guy was decent and didn't overcharge.",
    ], dict(title="Garage door is stuck again", summary="The garage door grinds and stops halfway. Sam recommended a repair person.",
            key_points=["Get it fixed before winter"], mood=dict(valence=-1, label="Annoyed"),
            todos=[todo("Call Sam's garage door guy", None, "Garage door")],
            topics=[topic("Home", "topic", None, "", "garage door"),
                    topic("Garage door", "topic", "Home", "The garage door that keeps sticking.", "The garage door is stuck again"),
                    topic("Sam", "person", None, "Neighbor.", "Sam next door")],
            people=["Sam"])),
    (28, 20, [
        "Talked to Mom about Thanksgiving.",
        "She wants to do it at her place again, which is fine, but I'm bringing the pies this year so she doesn't do everything.",
        "She sounded good. Better than last month.",
    ], dict(title="Thanksgiving plans with Mom", summary="Thanksgiving is at Mom's again; you're bringing the pies. She sounded better than last month.",
            key_points=["You're bringing pies"], mood=dict(valence=1, label="Warm"),
            todos=[todo("Get pie ingredients", None, "Family")],
            topics=[topic("Family", "topic", None, "Mom and the rest of the family.", "Talked to Mom"),
                    topic("Mom", "person", "Family", "Your mom.", "Mom about Thanksgiving")],
            people=["Mom"])),
    (24, 21, [
        "Bad day. The first full test export of Northwind failed.",
        "About two percent of customers came through with duplicate IDs, and nobody knows why.",
        "Priya was calm about it, which helped, but I felt it.",
        "I need to ask her whether the old system ever reused IDs after deletes.",
    ], dict(title="Northwind test export failed", summary="The first full test export failed: about 2% of customers had duplicate IDs. You suspect reused IDs after deletes.",
            key_points=["2% duplicate IDs"], mood=dict(valence=-2, label="Stressed"),
            todos=[todo("Ask Priya whether old IDs were reused after deletes", None, NW)],
            topics=[topic(NW, "project", WORK, "", "full test export of Northwind failed"),
                    topic("Priya", "person", None, "", "Priya was calm about it")],
            people=["Priya"])),
    (21, 12, [
        "Took Mom out to Lake Wren for a long walk today.",
        "The light on the water was unreal. I took a photo of the dock that I really like.",
        "We didn't talk about anything in particular. Just a good day.",
    ], dict(title="Long walk at Lake Wren", summary="A long, easy walk at Lake Wren with Mom, and a photo of the dock you love.",
            key_points=["The dock photo"], mood=dict(valence=2, label="Calm"), todos=[],
            topics=[topic("Lake Wren", "place", None, "The lake you walk at.", "out to Lake Wren"),
                    topic("Mom", "person", "Family", "", "Took Mom out")],
            people=["Mom"])),
    (18, 18, [
        "Back at the gym after two weeks off.",
        "Legs are going to hate me tomorrow.",
        "I want to keep it to three mornings a week, alternating with runs.",
    ], dict(title="Back at the gym", summary="Back at the gym after two weeks off, aiming for three mornings a week alternating with runs.",
            key_points=["Three mornings a week"], mood=dict(valence=1, label="Good"), todos=[],
            topics=[topic("Gym", "topic", "Health", "Workouts at the gym.", "Back at the gym")], people=[])),
    (15, 20, [
        "Mom's birthday is on the twentieth.",
        "I think a framed print of that Lake Wren dock photo would be perfect.",
        "Need to order it this week so it ships in time.",
    ], dict(title="Gift idea for Mom's birthday", summary="A framed print of the Lake Wren dock photo for Mom's birthday on the 20th; it needs ordering this week.",
            key_points=["Order this week"], mood=dict(valence=1, label="Excited"),
            todos=[todo("Order the framed Lake Wren print", 2, "Mom's birthday")],
            topics=[topic("Mom's birthday", "topic", "Family", "Mom's birthday on the 20th.", "Mom's birthday is on the twentieth"),
                    topic("Lake Wren", "place", None, "", "Lake Wren dock photo")],
            people=["Mom"])),
    (12, 13, [
        "Northwind cutover prep is eating my whole week.",
        "Priya and I walked through the export checklist line by line.",
        "Felt stuck on the validation step most of the afternoon.",
        "The duplicate ID thing is fixed, but the totals still don't match by a few hundred dollars.",
    ], dict(title="Stuck on Northwind validation", summary="Cutover prep took the week. Duplicate IDs are fixed, but validation totals are still off by a few hundred dollars.",
            key_points=["Totals off by a few hundred dollars"], mood=dict(valence=-1, label="Frustrated"), todos=[],
            topics=[topic(NW, "project", WORK, "", "Northwind cutover prep"),
                    topic("Priya", "person", None, "", "Priya and I")],
            people=["Priya"])),
    (10, 8, [
        "Dentist appointment moved to Thursday at nine.",
        "Dr. Alvarez's office called, they had a cancellation.",
        "So I need to leave the gym early that morning.",
    ], dict(title="Dentist moved to Thursday", summary="The dentist appointment with Dr. Alvarez is now Thursday at 9, so the gym session ends early.",
            key_points=["Thursday at 9"], mood=dict(valence=0, label="Neutral"),
            todos=[todo("Leave the gym early Thursday", None, "Dentist")],
            topics=[topic("Dentist", "topic", "Health", "Dental appointments.", "Dentist appointment"),
                    topic("Dr. Alvarez", "person", None, "Your dentist.", "Dr. Alvarez's office")],
            people=["Dr. Alvarez"])),
    (8, 21, [
        "Book club tonight was the best one in a while.",
        "Everyone actually finished The Overstory, which never happens.",
        "Dana made that soup again. We stayed until eleven.",
    ], dict(title="Best book club in a while", summary="Everyone finished The Overstory; Dana made soup and the evening ran late.",
            key_points=["Everyone finished the book"], mood=dict(valence=2, label="Happy"), todos=[],
            topics=[topic("Book club", "topic", None, "", "Book club tonight"),
                    topic("Dana", "person", None, "", "Dana made that soup")],
            people=["Dana"])),
    (6, 17, [
        "Northwind validation finally passes.",
        "The mismatch was refunds: the old system booked them a day late.",
        "Priya bought coffee for the whole team.",
        "Cutover is set for a week from Tuesday.",
    ], dict(title="Northwind validation passes", summary="The totals mismatch was late-booked refunds. Validation passes and cutover is set for Tuesday after next.",
            key_points=["Refunds booked a day late", "Cutover set"], mood=dict(valence=2, label="Relieved"), todos=[],
            topics=[topic(NW, "project", WORK, "", "Northwind validation finally passes"),
                    topic("Priya", "person", None, "", "Priya bought coffee")],
            people=["Priya"])),
    (4, 15, [
        "Planted the garlic in the back bed today.",
        "Late, but the ground isn't frozen yet.",
        "The garden is basically put to bed for winter.",
        "Once there's a hard freeze I'll mulch over it with the leaves.",
    ], dict(title="Garlic planted for winter", summary="Garlic is in the back bed and the garden is ready for winter; mulch after the first hard freeze.",
            key_points=["Garden done for the season"], mood=dict(valence=1, label="Content"),
            todos=[todo("Mulch the garlic bed after the first hard freeze", None, "Garden")],
            topics=[topic("Home", "topic", None, "", "back bed"),
                    topic("Garden", "topic", "Home", "The vegetable garden.", "Planted the garlic")],
            people=[])),
    (2, 22, [
        "Cutover is Tuesday and I'm more nervous than I expected.",
        "The export is solid. It's the rollback plan I keep worrying about.",
        "I'm going to send Priya the rollback checklist tomorrow so she can poke holes in it.",
        "And block Tuesday morning so nobody books me into anything.",
    ], dict(title="Nervous about Tuesday's cutover", summary="The export is solid but the rollback plan worries you. You'll send Priya the checklist and block Tuesday morning.",
            key_points=["Rollback plan", "Block Tuesday morning"], mood=dict(valence=-1, label="Anxious"),
            todos=[todo("Send Priya the rollback checklist", 0, NW), todo("Block Tuesday morning on the calendar", 1, NW)],
            topics=[topic(NW, "project", WORK, "", "Cutover is Tuesday"),
                    topic("Priya", "person", None, "", "send Priya the rollback checklist")],
            people=["Priya"])),
    (0, -2, [
        "Morning. Short run before work, legs felt good.",
        "Big week. Cutover tomorrow, and Mom's birthday on Sunday.",
        "I should call her about Saturday dinner plans.",
        "Oh, and I finally ordered the Lake Wren print last night, so the gift is handled.",
        "Also the garage door is making the noise again, so that fix didn't last.",
    ], dict(title="Before the big week", summary="A short run to start a busy week: cutover tomorrow, Mom's birthday Sunday, and the garage door is grinding again.",
            key_points=["Cutover tomorrow", "Mom's birthday Sunday"], mood=dict(valence=1, label="Focused"),
            todos=[todo("Call Mom about Saturday dinner", 4, "Mom's birthday")],
            topics=[topic("Running", "topic", "Health", "", "Short run before work"),
                    topic(NW, "project", WORK, "", "Cutover tomorrow"),
                    topic("Mom's birthday", "topic", "Family", "", "Mom's birthday on Sunday"),
                    topic("Garage door", "topic", "Home", "", "the garage door is making the noise again")],
            people=["Mom"])),
]

TODOS_DONE = [
    "Draft the Northwind cutover plan", "Read the first six chapters of The Overstory",
    "Add Northwind numbers to the planning doc", "Call Sam's garage door guy", "Get pie ingredients",
    "Ask Priya whether old IDs were reused after deletes", "Leave the gym early Thursday",
]

TOPIC_SUMMARIES = {
    NW: "You own the data export for moving Northwind off the old billing system, with Priya leading. "
        "The first test export failed on duplicate IDs; validation then stalled on totals until late-booked refunds "
        "turned out to be the cause. Cutover is this Tuesday, and the rollback plan is what's on your mind.",
    "Garden": "The garden is put to bed for winter, with garlic planted in the back bed and mulch planned after the first hard freeze.",
    "Running": "You got back to running in early November and it's become a habit: easy loops around the reservoir, "
               "better than expected in the cold.",
}


def peaks(seed: int, n: int = 96) -> list[float]:
    rng = random.Random(seed)
    return [round(max(0.08, min(1.0, 0.45 + 0.35 * math.sin(i / 3.1 + seed) + rng.uniform(-0.25, 0.25))), 3) for i in range(n)]


def placeholder_audio(path: Path, seconds: float, seed: int) -> None:
    """Quiet, speech-paced noise, so the player has something to play. Not a real voice."""
    rng = random.Random(seed)
    rate = 16_000
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = bytearray()
    for i in range(int(seconds * rate)):
        t = i / rate
        envelope = max(0.0, math.sin(t * 2 * math.pi * 2.6)) * (0.6 + 0.4 * math.sin(t * 0.9 + seed))
        frames += struct.pack("<h", int(rng.uniform(-1, 1) * 1800 * envelope))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))


def main(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    db_path = folder / "daybook.db"
    if db_path.exists():
        sys.exit(f"{db_path} already exists. Pick an empty folder; this script won't touch an existing journal.")
    # Point Claude at an address that doesn't answer, so the demo never calls the API.
    (folder / "settings.json").write_text(json.dumps({"anthropic_base_url": "http://127.0.0.1:9"}, indent=2))
    db = Database(db_path)
    db.migrate()

    now = datetime.now().astimezone().replace(microsecond=0)
    today = now.date()
    ids = []
    for n, (days_ago, hour, lines, u) in enumerate(ENTRIES):
        when = now - timedelta(hours=2) if hour < 0 else (now - timedelta(days=days_ago)).replace(hour=hour, minute=(n * 7) % 60, second=0)
        entry_id = when.strftime("%Y%m%d-%H%M%S") + "-demo"
        for t in u["todos"]:
            if isinstance(t["due_date"], int):
                t["due_date"] = (today + timedelta(days=t["due_date"])).isoformat()
        seconds, segments = 0.0, []
        for line in lines:
            length = round(0.42 * len(line.split()) + 0.6, 1)
            segments.append({"text": line, "start_s": seconds, "end_s": seconds + length})
            seconds = round(seconds + length + 0.4, 1)
        text = " ".join(lines)
        audio = f"audio/demo/{entry_id}.wav"
        placeholder_audio(folder / audio, seconds, n)
        with db.write() as c:
            c.execute(
                "INSERT INTO entries(id, created_at, recorded_at, local_date, source, status, transcript_raw, transcript,"
                " duration_s, waveform, audio_path, audio_expires_at, language, updated_at)"
                " VALUES (?, ?, ?, ?, 'mic', 'done', ?, ?, ?, ?, ?, ?, 'en', ?)",
                (entry_id, when.isoformat(), when.isoformat(), when.date().isoformat(), text, text, seconds,
                 to_json(peaks(n)), audio, (when + timedelta(days=60)).isoformat(), when.isoformat()),
            )
            for i, s in enumerate(segments):
                c.execute("INSERT INTO entry_segments(entry_id, idx, text, start_s, end_s) VALUES (?, ?, ?, ?, ?)",
                          (entry_id, i, s["text"], s["start_s"], s["end_s"]))
        file_entry(db, entry_id, Understanding.model_validate(u), segments)
        ids.append(entry_id)

    with db.write() as c:
        for i, text in enumerate(TODOS_DONE):
            done = (now - timedelta(days=30 - i * 4)).isoformat()
            c.execute("UPDATE todos SET done_at = ?, done_source = 'ticked' WHERE text = ?", (done, text))
        # A later entry sounds like it finished an earlier to-do.
        c.execute(
            "UPDATE todos SET suggested_done_entry = ?, suggested_done_quote = ? WHERE text LIKE 'Order the framed%'",
            (ids[-1], "I finally ordered the Lake Wren print last night, so the gift is handled."),
        )
        for name, summary in TOPIC_SUMMARIES.items():
            c.execute(
                "UPDATE topics SET summary = ?, summary_mentions ="
                " (SELECT count(*) FROM entry_topics et WHERE et.topic_id = topics.id) WHERE name = ?",
                (summary, name),
            )
        for term, sounds, note in [("Northwind", ["North Wind", "Northwinds"], "The client"),
                                   ("Priya", ["Pria", "Pre-ya"], None), ("Lake Wren", ["Lake Ren"], None)]:
            c.execute("INSERT INTO vocabulary(term, sounds_like, note, created_at) VALUES (?, ?, ?, ?)",
                      (term, json.dumps(sounds), note, now.isoformat()))

        # Follow-up questions on this morning's entry.
        latest = ids[-1]
        segs = c.execute("SELECT text, start_s FROM entry_segments WHERE entry_id = ? ORDER BY idx", (latest,)).fetchall()
        for i, (q, about) in enumerate([
            ("What happened with the garage door repair the first time?", "the garage door is making the noise again"),
            ("What are the Saturday dinner plans for Mom's birthday?", "call her about Saturday dinner plans"),
        ]):
            start = next(r["start_s"] for r in segs if about in r["text"])
            c.execute("INSERT INTO followups(entry_id, idx, question, about, start_s, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                      (latest, i, q, about, start, now.isoformat()))

        # A weekly rollup for last week and a monthly one for last month.
        monday = today - timedelta(days=today.weekday() + 7)
        sunday = monday + timedelta(days=6)
        week_ids = [e for e in ids if monday.strftime("%Y%m%d") <= e[:8] <= sunday.strftime("%Y%m%d")]
        c.execute(
            "INSERT INTO rollups(kind, start_date, end_date, title, content, entry_ids, model, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("weekly", monday.isoformat(), sunday.isoformat(), f"{monday:%B} {monday.day} to {sunday:%B} {sunday.day}" if monday.month != sunday.month else f"{monday:%B} {monday.day} to {sunday.day}",
             json.dumps({
                 "short": "A week that turned around. Northwind validation went from stuck to passing once the refund timing showed up, "
                          "book club was the best in months, and the garlic went in just before the ground froze. "
                          "By the weekend your attention had moved to Tuesday's cutover.",
                 "by_topic": [
                     {"topic": NW, "text": "Validation passed after you traced the mismatch to refunds booked a day late. Cutover is set for Tuesday; the rollback plan is the open worry."},
                     {"topic": "Book club", "text": "Everyone finished The Overstory and the evening at Dana's ran until eleven."},
                     {"topic": "Garden", "text": "Garlic is planted in the back bed; mulch waits for the first hard freeze."},
                     {"topic": "Dentist", "text": "The appointment moved to Thursday at 9 with Dr. Alvarez."},
                 ],
                 "mood_note": "Frustrated early in the week, relieved by midweek, and a little anxious by Sunday night.",
                 "going_forward": ["Send Priya the rollback checklist", "Block Tuesday morning for the cutover", "Order Mom's print in time for the 20th"],
             }), json.dumps(week_ids), "claude-opus-5-5", (datetime.combine(sunday, datetime.min.time()).astimezone() + timedelta(hours=20)).isoformat()),
        )
        first = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
        last = today.replace(day=1) - timedelta(days=1)
        month_ids = [e for e in ids if first.strftime("%Y%m%d") <= e[:8] <= last.strftime("%Y%m%d")]
        c.execute(
            "INSERT INTO rollups(kind, start_date, end_date, title, content, entry_ids, model, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("monthly", first.isoformat(), last.isoformat(), f"{first:%B %Y}", json.dumps({
                "short": "Northwind took most of the month: a failed test export, then a long hunt for duplicate IDs. "
                         "Running became a habit again, Thanksgiving was at Mom's, and a walk at Lake Wren was the high point.",
                "by_topic": [
                    {"topic": NW, "text": "The first full export failed on duplicate customer IDs; you traced it to IDs reused after deletes."},
                    {"topic": "Running", "text": "Four-mile mornings in the frost; it's a habit again."},
                    {"topic": "Family", "text": "Thanksgiving at Mom's, with you on pies. She sounded better than in October."},
                ],
                "mood_note": "Mostly good, with one hard stretch around the failed export.",
                "going_forward": ["Northwind validation totals", "Mom's birthday gift"],
            }), json.dumps(month_ids), "claude-opus-5-5", (datetime.combine(last + timedelta(days=1), datetime.min.time()).astimezone() + timedelta(hours=9)).isoformat()),
        )

        # A saved chat, with answers that point back to entries.
        chat = c.execute("INSERT INTO chats(title, created_at, updated_at) VALUES (?, ?, ?)",
                         ("What's left before the Northwind cutover?", now.isoformat(), now.isoformat())).lastrowid
        question = "What's left before the Northwind cutover?"
        c.execute("INSERT INTO chat_messages(chat_id, role, content, display, created_at) VALUES (?, ?, ?, ?, ?)",
                  (chat, "user", json.dumps([{"type": "text", "text": question}]),
                   json.dumps({"blocks": [{"text": question, "citations": []}]}), now.isoformat()))

        def cite(entry_id: str, seg: int) -> dict:
            e = c.execute("SELECT title, recorded_at FROM entries WHERE id = ?", (entry_id,)).fetchone()
            s = c.execute("SELECT text, start_s FROM entry_segments WHERE entry_id = ? AND idx = ?", (entry_id, seg)).fetchone()
            return {"entry_id": entry_id, "title": e["title"], "recorded_at": e["recorded_at"], "segment": seg,
                    "start_s": s["start_s"], "cited_text": s["text"]}

        blocks = [
            {"text": "The export itself looks done. ", "citations": []},
            {"text": "Validation passed once you found that refunds were booked a day late", "citations": [cite(ids[16], 1)]},
            {"text": ". Two things are still open:\n\n- **The rollback checklist.** ", "citations": []},
            {"text": "You planned to send it to Priya so she could poke holes in it", "citations": [cite(ids[18], 2)]},
            {"text": ", and the to-do is still open.\n- **Your calendar.** ", "citations": []},
            {"text": "You meant to block Tuesday morning", "citations": [cite(ids[18], 3)]},
            {"text": ".\n\nThe rollback plan is the part you've said you're most nervous about, so it may be worth walking through it with Priya today.", "citations": []},
        ]
        c.execute("INSERT INTO chat_messages(chat_id, role, content, display, status, created_at) VALUES (?, ?, ?, ?, 'done', ?)",
                  (chat, "assistant", "[]", json.dumps({
                      "blocks": blocks,
                      "steps": ["Searching your notes for “Northwind cutover”", "Reading “Nervous about Tuesday's cutover”", "Checking open to-dos"],
                      "entries_used": [ids[16], ids[18]],
                  }), now.isoformat()))

        # Something in Trash.
        c.execute("UPDATE todos SET deleted_at = ?, deleted_by = 'you' WHERE text = 'Get pie ingredients'", (now.isoformat(),))
        c.execute("UPDATE entries SET deleted_at = ? WHERE id = ?", ((now - timedelta(days=1)).isoformat(), ids[2]))

    # Tidy-up suggestions, stored exactly as a real review would store them.
    t = {r["name"]: r["id"] for r in db.all("SELECT id, name FROM topics")}
    changes = tidy.TidyOut(changes=[
        tidy.TidyChange(action="merge", topic_ids=[t["Morning runs"]], target_id=t["Running"], new_name=None,
                        reason="Both are about your runs.", sure=True),
        tidy.TidyChange(action="move", topic_ids=[t["Dr. Alvarez"]], target_id=t["Dentist"], new_name=None,
                        reason="Dr. Alvarez only comes up about dental appointments.", sure=True),
        tidy.TidyChange(action="group", topic_ids=[t["Priya"], t["Dana"], t["Sam"]], target_id=None, new_name="People",
                        reason="Keeps the friends and colleagues you mention together.", sure=False),
        tidy.TidyChange(action="archive", topic_ids=[t["Sleep"]], target_id=None, new_name=None,
                        reason="Mentioned once, six weeks ago.", sure=True),
    ])

    class Canned:
        def structured(self, **_):
            return changes

    tidy.review(db, Canned(), "claude-opus-5-5")

    # A weekly backup into a folder next to the journal, with one backup made.
    backups = folder.parent / f"{folder.name} backups"
    settings = json.loads((folder / "settings.json").read_text())
    settings["backup"] = {"folder": str(backups), "every": "weekly", "keep": 10, "include_audio": True}
    (folder / "settings.json").write_text(json.dumps(settings, indent=2))
    paths = Paths(folder)
    paths.ensure()
    backup.create(db, paths, backups, include_audio=True, keep=10)
    print(f"Made a demo journal with {len(ids)} entries in {folder}, and a backup in {backups}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(Path(sys.argv[1]))
