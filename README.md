# Daybook

A private voice journal for Windows. You talk about your day. Daybook transcribes the recording on your own GPU, then uses Claude to fix names, summarize it, pick out to-dos and mood, and file it under topics that grow as you use it. Later you can search it, ask questions about it, and read weekly and monthly rollups.

![The Today screen: a record button, a follow-up question, today's entries and open to-dos](docs/screenshots/today.png)

- **Talk, don't type.** Press record, or drop in a voice memo from your phone.
- **Audio stays on your computer.** Transcription runs locally. Only the transcript text goes to Claude.
- **Organizes itself.** Topics, people, places and projects are created and linked as they come up, and you can reorganize them.
- **Nothing is deleted behind your back.** The only automatic deletion is audio after 60 days (you can change this). Transcripts and notes are kept until you delete them, and deleting goes through Trash first.

All screenshots in this README use a made-up demo journal ([how they're made](#demo-data-and-screenshots)).

## Contents

- [Setup](#setup)
- [Using Daybook](#using-daybook)
  - [Record or upload](#record-or-upload)
  - [What happens to a recording](#what-happens-to-a-recording)
  - [Read and fix an entry](#read-and-fix-an-entry)
  - [Follow-up questions](#follow-up-questions)
  - [Topics](#topics)
  - [Tidy up topics](#tidy-up-topics)
  - [Search](#search)
  - [Chat](#chat)
  - [To-dos](#to-dos)
  - [Mood](#mood)
  - [Rollups](#rollups)
  - [Trash](#trash)
  - [Settings](#settings)
- [Your data and privacy](#your-data-and-privacy)
- [What it costs](#what-it-costs)
- [Troubleshooting](#troubleshooting)
- [Development](#development)

## Setup

You need:

- Windows 10 or 11.
- An NVIDIA GPU with about 5 GB of free memory. Without one it still works on the CPU, just slowly.
- A Claude API key from [console.anthropic.com](https://console.anthropic.com) (under **API Keys**). Use is billed to that account.

Then:

1. Download or clone this folder.
2. Right-click `install.ps1` and choose **Run with PowerShell**, or run:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   ```

   This installs [uv](https://docs.astral.sh/uv/) if needed and creates a private Python environment in `.venv`. It downloads the speech and search models once (about 5.5 GB) and adds **Daybook** to your desktop. It doesn't need admin rights. It doesn't change system Python, CUDA, drivers, WSL or Docker.
3. Open Daybook from the desktop shortcut. In **Settings**, paste your Claude API key and press **Test**. The key is stored in Windows Credential Manager, not in a file.

Install options:

| Option | What it does |
|---|---|
| `-NoShortcut` | Skips the desktop shortcut |
| `-SkipModel` | Waits until the first recording to download the speech model |
| `-Model cohere-transcribe-2-nano` | Uses the smaller, faster model (slightly less accurate) |

**Updating:** get the latest version of this folder (`git pull`), then run `install.ps1` again. Your journal lives elsewhere (see [Your data and privacy](#your-data-and-privacy)), so updating never touches it. After an update, Daybook upgrades its database the first time it starts.

## Using Daybook

### Record or upload

Press **New recording** in the sidebar, or the big microphone on **Today**, and talk. Press the button again to stop and save, or **Discard** to throw the recording away. The level meter shows that the microphone is hearing you.

![Recording in progress, with a timer and level meter](docs/screenshots/recording.png)

To add a voice memo you recorded elsewhere, drag the file onto **Drop a voice memo here**, or click **browse your files**. iPhone `.m4a`, `.mp3` and `.wav` files work. Daybook uses the file's own recording time, so a memo from last Tuesday is filed under last Tuesday.

The **Today** screen also shows:

- **Your day so far:** a timeline of today's entries. Each bar is colored by mood.
- **Entries:** today's entries, with their summaries.
- **Open to-dos:** tick the box to mark one done, or click its text to edit it.
- Any **follow-up questions** waiting for you (see [Follow-up questions](#follow-up-questions)).

### What happens to a recording

When you stop, the entry appears right away with its progress, and you can keep using Daybook while it works:

1. **Transcribe.** Cohere Transcribe 2 runs on your GPU and produces a transcript with timings for each sentence. The model loads when needed and unloads after a few idle minutes, so games and other apps get the GPU back.
2. **Fix names.** Claude corrects words that were misheard as names and terms you use, such as people, places, projects and anything in your [vocabulary](#settings).
3. **Understand.** Claude writes a title and short summary, lists key points, rates the mood (from low to high, with a word like "Anxious" or "Relieved"), and pulls out any to-dos, with due dates if you said one.
4. **File.** The entry is filed under existing topics, or new ones when needed. People, places and projects become topics too. Topics mentioned together get linked.
5. **Ask, if useful.** Claude may come up with up to three short [follow-up questions](#follow-up-questions).

If there's no API key yet, the transcript is saved and the entry waits. It's finished automatically once you add a key.

### Read and fix an entry

Click any entry to open it.

![An entry: summary, transcript with an audio player, topics, to-dos and related entries](docs/screenshots/entry.png)

- **Listen:** play the recording, or click a timestamp to hear that sentence.
- **Filed under:** the entry's topics and people. Click one to open it.
- **To-dos from this entry:** tick them off or click to edit them.
- **Related entries:** other entries about the same things.
- **Edit note:** fix the title, summary, or any misheard words in the transcript. Timings stay attached to each sentence. If you changed the transcript, Daybook offers to update the summary, to-dos and topics from it. To-dos you've edited or ticked off are kept.
- **It learns from your fixes.** If you corrected the same misheard word (say "Pria" to "Priya"), Daybook offers to add it to your vocabulary, so it's fixed automatically next time.
- **Move to Trash:** see [Trash](#trash).

### Follow-up questions

After an entry is filed, Daybook sometimes asks up to three short questions about it. They're only asked when something seems worth adding, such as a loose end, or a plan without a date. They show up on **Today**; press **Answer** or **Not this time**.

![Answering a follow-up question, by voice or by typing](docs/screenshots/followup.png)

Answer out loud with the microphone button, or type. **Show that part** plays the moment in the recording the question is about. **Skip this question** moves on; **That's all for now** stops for this entry. Your answers are added to the entry, and the entry is filed again with them. You can turn questions off, or only ask them after longer entries, in [Settings](#settings).

### Topics

**Topics** shows everything you talk about, as a graph or a tree.

![The topic graph: dots for topics, solid lines for "belongs to", dashed lines for "mentioned together"](docs/screenshots/topics-graph.png)

- Bigger dots come up more often. A solid line means one topic belongs to another (Gym belongs to Health). A dashed line means the two are often mentioned together.
- **Showing** picks the period: the last 30 or 90 days, the last year, or all time.
- **Find a topic** highlights one by name.
- **Drag a topic** to move it, and use **+** and **−** to zoom. **Save layout** keeps your arrangement, and the graph opens that way from then on. **Reset view** goes back to your saved layout (or the automatic one if you haven't saved one). **Use automatic layout** forgets your saved layout.

Click a topic, or switch to **Tree**, to see what you've said about it.

![The topic tree with the Northwind migration topic open](docs/screenshots/topic-detail.png)

Each topic has a running summary that's updated as new mentions come in, the topics it comes up with, and every mention with the words you used. From here you can **Rename** a topic (the old name keeps working, so future mentions still land here), **Move** it under another topic, or **Search in this topic**.

### Tidy up topics

Topics are created automatically, so over time you may end up with near-duplicates ("Morning runs" and "Running") or topics that belong under another. Press **Tidy up** on the Topics screen and then **Review my topics**. Claude looks at the whole index and suggests changes.

![Tidy up: suggested merges, moves, groupings and archives, each with a reason](docs/screenshots/tidy.png)

| Change | What happens |
|---|---|
| **Merge** | One topic goes into another. Its entries, to-dos and sub-topics move over, and its name becomes an alternate name, so future mentions land in the right place. |
| **Rename** | A clearer name. The old name keeps working. |
| **Move** | Puts a topic under another, or back at the top level. |
| **Group** | Puts several topics under one parent, which can be a new topic. |
| **Archive** | Hides a topic that's unlikely to come up again. Mentioning it later brings it back. |

Suggestions marked **Not sure** start unticked. Tick what you want and press **Apply**. Nothing is deleted. Every change appears under **Recent changes** with an **Undo** button that puts things back exactly as they were.

### Search

**Search** finds entries by what you said or what you meant.

![Search results for "northwind", with matching topics and a shortcut to Chat](docs/screenshots/search.png)

- **Words and meaning** also finds entries that say the same thing in other words ("dentist" finds "teeth cleaning"). This uses a small model on your computer, so nothing is sent anywhere. **Exact words only** matches the words as typed.
- Filter by **when**, **topic**, **mood**, or entries that **have to-dos**.
- Each result shows the matching sentence. Click it to open the entry at that point.
- **Ask about "…"** sends your search to [Chat](#chat) when you'd rather have an answer than a list.

### Chat

**Chat** answers questions about your journal in plain English: "What's left before the Northwind cutover?", "When did I last see Dana?", "How has my sleep been this month?"

![A chat answer with dated links back to the entries it used](docs/screenshots/chat.png)

Claude searches and reads your entries, topics, to-dos and rollups to answer. Every claim links back to the entry it came from: click a date to open that entry at the exact sentence. Chats are saved in the list on the left. You can **Pin** the ones you want to keep handy, or **Move to Trash** the ones you don't.

### To-dos

To-dos come from your entries, and you can add your own with **Add a to-do**.

![To-dos grouped by due date, with a "Sounds done?" suggestion](docs/screenshots/todos.png)

- **By due date** groups them into Overdue, Due this week, Later, No due date and Done in the last 7 days. **By topic** groups them by what they're about.
- Tick the box to mark one done. **From** links to the entry it came from.
- **Sounds done?** If you later mention finishing something ("I finally ordered the print"), Daybook asks whether to tick it off. It never ticks one off on its own.

Click a to-do's text to edit it:

![Editing a to-do: text, notes, due date and topic](docs/screenshots/todo-editor.png)

Add notes (context, links, who to call), set or clear the due date, or change the topic. To-dos you've edited are kept as they are if the entry is filed again. **Delete** moves the to-do to Trash, with an **Undo** right away.

### Mood

**Mood** shows how your entries felt over the last 4 weeks, 3 months or year.

![Mood over four weeks: a dot per entry, a 7-day average, and topics that come up on better and harder days](docs/screenshots/mood.png)

Each dot is an entry, colored from low to high; hover over it to see which one, and click to open it. The line is a 7-day average. Below the chart:

- **Often on your better days** and **Often on your harder days**: topics that come up more on good or hard days than usual. For example, "Lake Wren, 2 of 7" means it came up in 2 of the 7 entries that felt good.
- **Words that came up**: the mood words used for your entries.

**Show as a table** lists every entry instead of the chart.

### Rollups

**Rollups** are summaries of a week or a month, written for you. By default a weekly one arrives Sunday at 8 PM, and a monthly one on the 1st. You can also turn on daily ones, or press **Write one for any dates**.

![A weekly rollup: the week in short, by topic, mood by day, and to-dos](docs/screenshots/rollups.png)

Each rollup has the period in short, a note per topic, mood by day (or by week, in a monthly one), to-dos started and finished, and threads to carry forward. **Ask about this week** opens a chat about that period. **Rewrite** writes it again, for example after you've edited entries; the earlier version goes to Trash.

### Trash

Deleting an entry, chat, to-do or rollup moves it to **Trash** (at the bottom of the sidebar). Nothing in Trash is deleted on its own.

![Trash with a to-do and an entry, each with Restore and Delete for good](docs/screenshots/trash.png)

**Restore** puts something back as it was. **Delete for good** and **Empty Trash…** are the only ways to permanently delete your content. Both ask first, name exactly what will be deleted, and say it can't be undone. Deleting an entry for good also deletes its transcript, audio, to-dos and follow-up answers.

### Settings

![Settings: Claude API key, microphone and transcription](docs/screenshots/settings.png)

| Section | What you can set |
|---|---|
| **Claude API key** | Paste, test, replace or remove your key. |
| **Recording** | Which microphone to use. |
| **Transcription** | The speech model (standard or the lighter Nano), the language, and how long the model stays loaded on the GPU when idle. |
| **Topics** | How readily Daybook creates new topics instead of reusing existing ones. |
| **Follow-up questions** | Ask them, only for longer entries, or never. |
| **Rollups** | Which rollups are written automatically: daily, weekly, monthly. |
| **Claude models** | Which Claude model does each job (fixing names, understanding, topics, chat, rollups and tidy-up), and what you've used so far. |
| **Storage** | Open the data folder, open Trash, and choose how long audio is kept (14 days to a year). |
| **Vocabulary** | Names and terms that tend to be misheard, with what they sound like. People, places and projects from your topics are included automatically. |

## Your data and privacy

Everything is in `%USERPROFILE%\Daybook`, outside this folder:

| In the folder | What's in it |
|---|---|
| `daybook.db` | Entries, transcripts, topics, to-dos, chats, rollups (SQLite) |
| `audio\` | Recordings. Each one is deleted automatically when it reaches the age you chose (60 days by default). |
| `notes\` | A Markdown copy of every entry and topic, with links between them. You can open it as an [Obsidian](https://obsidian.md) vault. |
| `settings.json` | Your settings (not the API key) |
| `logs\` | App logs, for troubleshooting |

- **What goes to Claude:** transcript text, your follow-up answers, and the topic and to-do lists needed to file an entry. Chat questions, and the entries Chat reads to answer them. Audio never leaves your computer.
- **What stays local:** audio, transcription, and the search model that finds entries by meaning.
- **Deletion:** audio expires as above. Nothing else is ever deleted unless you delete it, and deleting always goes through [Trash](#trash) first.
- Daybook only listens on your own computer (127.0.0.1), with a new access token each time it starts.

To keep the journal somewhere else, set the `DAYBOOK_DATA_DIR` environment variable to another folder.

## What it costs

Daybook itself is free. Claude use is billed to your API key's account:

- Each entry takes a few calls (fixing names, understanding and filing), plus one more if you answer follow-up questions.
- Chat costs depend on how much it reads to answer.
- Rollups are written weekly and monthly by default, and only when there are entries in the period.

**Settings → Claude models** shows what you've used, by task. To spend less, choose a smaller model for some jobs there.

## Troubleshooting

- **Entries say they're waiting for a key.** Add your key in Settings. Waiting entries finish on their own afterwards.
- **Transcription is slow.** Without an NVIDIA GPU it runs on the CPU. The Nano model (**Settings → Transcription**) is faster.
- **The wrong microphone is used.** Pick one in **Settings → Recording**.
- **A name keeps coming out wrong.** Add it under **Settings → Vocabulary** with what it sounds like, or fix it once in an entry and accept the offer to remember it.
- **Something else went wrong.** The `logs` folder in your data folder has details. An entry that failed shows what went wrong and a **Retry** button.

## Development

```powershell
uv sync                              # Python environment, including test tools
uv run pytest                        # backend tests
uv run ruff check src tests          # lint
uv run daybook --browser --port 8765 # run the backend, open the printed URL in a browser
```

The UI is React + TypeScript + Tailwind in `frontend/`:

```powershell
cd frontend
npm install
npm run dev     # hot-reloading UI on http://localhost:5173; it proxies /api to port 8765
npm run build   # writes the production UI into src/daybook/web (committed, so users don't need Node)
```

When you run the dev UI, start the backend with `$env:DAYBOOK_DEV_TOKEN = 'dev'` and open `http://localhost:5173/#token=dev`. Set `DAYBOOK_DATA_DIR` to a scratch folder so testing doesn't touch your real journal.

### Demo data and screenshots

`scripts/demo_data.py` fills an empty folder with a made-up journal: 20 entries over seven weeks, with topics, to-dos, follow-up questions, a chat, rollups, tidy-up suggestions and something in Trash. Its settings point Claude at an address that doesn't answer, so the demo never calls the API.

```powershell
uv run python scripts/demo_data.py C:\Temp\daybook-demo
$env:DAYBOOK_DATA_DIR = 'C:\Temp\daybook-demo'; $env:DAYBOOK_DEV_TOKEN = 'dev'
uv run daybook --browser --port 8766
```

With that running, `scripts/screenshots.mjs` captures the README screenshots with headless Chrome or Edge (Node 22 or later, no packages). It replaces the API key hint and the data folder path in what the page shows. It also simulates the recording screen, so the microphone is never used.

```powershell
node scripts/screenshots.mjs http://127.0.0.1:8766 dev docs/screenshots
```

### Layout

| Path | Purpose |
|---|---|
| `src/daybook/app.py` | Entry point: starts the local server, background jobs and the app window |
| `src/daybook/api.py` | HTTP API (127.0.0.1 only, per-launch token) |
| `src/daybook/pipeline.py` | Background queue: transcribe, correct, understand, file |
| `src/daybook/transcribe/` | Cohere Transcribe 2 on the GPU, plus a fake engine for tests |
| `src/daybook/processing.py` | Claude calls for an entry, vocabulary fixes, topic filing |
| `src/daybook/prompts.py` | Every prompt sent to Claude |
| `src/daybook/topics.py`, `tidy.py` | Topic index, graph, and tidy-up with undo |
| `src/daybook/search.py`, `embeddings.py` | Keyword and by-meaning search |
| `src/daybook/chat.py` | Chat: Claude with tools that read your journal |
| `src/daybook/todos.py`, `followups.py`, `learn.py` | To-dos, follow-up questions, learning vocabulary from edits |
| `src/daybook/mood.py`, `rollups.py` | Mood overview, and scheduled rollups |
| `src/daybook/trash.py`, `retention.py` | Trash, and the audio retention job |
| `src/daybook/mirror.py` | Markdown copy in `notes\` |
| `src/daybook/db.py` | SQLite schema and migrations |
| `frontend/src/pages/` | One file per screen |
| `scripts/` | Demo data, screenshots, icon |
| `docs/DESIGN.md` | The design, the reasons behind it, and the build phases |
