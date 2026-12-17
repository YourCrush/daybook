# Daybook

[![Checks](https://github.com/YourCrush/daybook/actions/workflows/checks.yml/badge.svg)](https://github.com/YourCrush/daybook/actions/workflows/checks.yml)

A private voice journal for Windows and macOS. You talk about your day. Daybook transcribes the recording on your own computer, then fixes names, summarizes it, picks out to-dos and mood, and files it under topics that grow as you use it. You choose what does that second part: Claude, or a free model that runs on your computer too ([still being tested](#claude-or-a-model-on-your-computer)). Later you can search it, ask questions about it, and ask for weekly and monthly rollups.

![The Today screen: a record button, a follow-up question, today's entries and open to-dos](docs/screenshots/today.png)

- **Talk, don't type.** Press record, press **Ctrl+Alt+D** from any app, or drop in a voice memo from your phone.
- **Audio stays on your computer.** Transcription always runs locally. With Claude, only text goes out. With a [local model](#claude-or-a-model-on-your-computer), nothing you record or write does.
- **Organizes itself.** Topics, people, places and projects are created and linked as they come up, and you can reorganize them.
- **Nothing is deleted behind your back.** The only automatic deletion is audio after 60 days (you can change this). Transcripts and notes are kept until you delete them, and deleting goes through Trash first.
- **No surprise bills.** Rollups are only written when you ask (or when you turn on a schedule), and Daybook shows what one will cost first.

All screenshots in this README use a made-up demo journal ([how they're made](#demo-data-and-screenshots)).

## Contents

- [Setup](#setup)
  - [Windows](#windows)
  - [Mac](#mac)
  - [Claude, or a model on your computer](#claude-or-a-model-on-your-computer)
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
  - [Backup and restore](#backup-and-restore)
  - [Shortcut and tray](#shortcut-and-tray)
  - [Settings](#settings)
- [Your data and privacy](#your-data-and-privacy)
- [What it costs](#what-it-costs)
- [Troubleshooting](#troubleshooting)
- [Development](#development)

## Setup

To use Claude, get an API key from [console.anthropic.com](https://console.anthropic.com) (under **API Keys**). Use is billed to that account. To keep everything on your computer instead, you don't need an account or a key: see [Claude, or a model on your computer](#claude-or-a-model-on-your-computer).

### Windows

You need:

- Windows 10 or 11.
- An NVIDIA GPU with about 5 GB of free memory. Without one it still works on the CPU, just slowly.

Then:

1. Download or clone this folder.
2. Right-click `install.ps1` and choose **Run with PowerShell**, or run:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   ```

   This installs [uv](https://docs.astral.sh/uv/) if needed and creates a private Python environment in `.venv`. It downloads the speech and search models once (about 5.5 GB) and adds **Daybook** to your desktop. It doesn't need admin rights. It doesn't change system Python, CUDA, drivers, WSL or Docker.
3. Open Daybook from the desktop shortcut. In **Settings**, paste your Claude API key and press **Test**, or choose **On this computer**. The key is stored in Windows Credential Manager, not in a file.

Install options:

| Option | What it does |
|---|---|
| `-NoShortcut` | Skips the desktop shortcut |
| `-SkipModel` | Waits until the first recording to download the speech model |
| `-Model cohere-transcribe-2-nano` | Uses the smaller, faster speech model (slightly less accurate) |
| `-LocalAI gemma-4-12b` | In testing: uses a [local model](#claude-or-a-model-on-your-computer) instead of Claude, and downloads it now |

**Updating:** get the latest version of this folder (`git pull`), then run `install.ps1` again. Your journal lives elsewhere (see [Your data and privacy](#your-data-and-privacy)), so updating never touches it. After an update, Daybook upgrades its database the first time it starts.

### Mac

You need a Mac with Apple silicon (M1 or later) and macOS 13 or later, with about 6 GB of free disk space. An Intel Mac works too, but transcription runs on the CPU and is slow; the Nano model helps.

1. Download or clone this folder.
2. In Terminal, in this folder, run:

   ```bash
   ./install.sh
   ```

   This installs [uv](https://docs.astral.sh/uv/) if needed, creates a private Python environment in `.venv`, downloads the models (about 5.5 GB) and adds **Daybook** to `~/Applications`. It doesn't need admin rights or change system Python. Options: `--model cohere-transcribe-2-nano` for the smaller speech model, `--skip-model` to download it on the first recording, `--no-app` to skip the app, `--local-ai gemma-4-12b` to use a [local model](#claude-or-a-model-on-your-computer) instead of Claude (in testing).
3. Open Daybook from `~/Applications` (or Spotlight). The first time you record, macOS asks to let Daybook use the microphone; choose **Allow**.
4. In **Settings**, paste your Claude API key and press **Test**, or choose **On this computer**. The key is stored in your Keychain.
5. For the [shortcut](#shortcut-and-tray) to work from other apps, allow Daybook in **System Settings → Privacy & Security → Accessibility**. Settings in Daybook tells you if it's needed.

Transcription uses the Mac's GPU. If a part of the speech model doesn't run there, Daybook falls back to the CPU for that recording on its own. To always use the CPU, set `DAYBOOK_DEVICE=cpu`.

> Mac support is checked automatically on GitHub's Mac machines (tests, the installer, and a transcription run) but hasn't been used day to day yet. If something's off, the `logs` folder in `~/Daybook` has details; please open an issue.

To update, `git pull` and run `./install.sh` again.

### Claude, or a model on your computer

> **The local option is still being tested.** Its automated tests use a stand-in for the model; it hasn't been tried with a real one yet. Expect rough edges, and treat the quality, speed and hardware figures below as estimates. If something fails or a summary is poor, please [open an issue](https://github.com/YourCrush/daybook/issues) with the model you chose, your graphics card and what happened. Leave out anything private from your journal. Using Claude isn't affected.

Turning speech into text always happens on your computer. The next step, writing summaries and filing entries, finding to-dos and mood, and answering questions, can be done in one of two ways. Choose under **Settings → Who writes your notes**:

| | Claude (the default) | On this computer (in testing) |
|---|---|---|
| **What leaves your computer** | Transcript text, your questions, and the entries needed to answer them. Never audio. | Nothing you record or write |
| **Quality** | Best | Lower. It misses more details and makes more mistakes, especially the small model. |
| **Cost** | Billed to your API key, usually cents per entry | Free |
| **Speed** | Seconds | Seconds to minutes, depending on your graphics card |
| **You need** | An API key and internet | A one-time download and a fairly recent computer |

Daybook does the downloading. When you choose **On this computer**, it suggests a model that fits your hardware, shows the progress, and checks that the files are exactly the ones it expects. An interrupted download picks up where it stopped.

![Settings with "On this computer" chosen and a model downloading](docs/screenshots/local-ai.png)

| Model | Download | Runs well on |
|---|---|---|
| **Gemma 4 E4B** (small) | 5.2 GB | 8 GB of GPU memory, or 16 GB of memory without a GPU (slow) |
| **Gemma 4 12B** (medium) | 7.0 GB | 12 GB of GPU memory, or a Mac with 16 GB |
| **Gemma 4 26B** (large) | 14.4 GB | 24 GB of GPU memory, or a Mac with 32 GB |

- **Nothing is downloaded unless you choose it.** If you use Claude, none of this is on your computer.
- **Removing a model** in Settings frees its space. Removing the last one removes everything the local option added.
- **Daybook never switches on its own.** If the local model isn't ready or has a problem, entries wait or show an error. They're never sent to Claude instead.
- **Switching back to Claude** asks first, because Chat and rollups can then send older entries, including ones made while everything ran locally.
- **The GPU is shared.** The local model and the speech model take turns, and both unload when idle.
- The internet is still used to download models, and nothing about your journal is sent when that happens.

The models are [Gemma 4](https://huggingface.co/google) by Google (Apache 2.0 license), run with [llama.cpp](https://github.com/ggml-org/llama.cpp) (MIT license). This option isn't available on Intel Macs.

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
   The next steps are done by Claude or by the [local model](#claude-or-a-model-on-your-computer), whichever you chose.
2. **Fix names.** It corrects words that were misheard as names and terms you use, such as people, places, projects and anything in your [vocabulary](#settings).
3. **Understand.** It writes a title and short summary, lists key points, rates the mood (from low to high, with a word like "Anxious" or "Relieved"), and pulls out any to-dos, with due dates if you said one.
4. **File.** The entry is filed under existing topics, or new ones when needed. People, places and projects become topics too. Topics mentioned together get linked.
5. **Ask, if useful.** It may come up with up to three short [follow-up questions](#follow-up-questions).

If there's no API key yet, or the local model is still downloading, the transcript is saved and the entry waits. It's finished automatically once that's done.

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

Daybook reads each question aloud as it appears, using your computer's built-in voice; press the speaker button next to a question to hear it again, or turn this off in Settings. Answer out loud with the microphone button, or type. **Show that part** plays the moment in the recording the question is about. **Skip this question** moves on; **That's all for now** stops for this entry. Your answers are added to the entry, and the entry is filed again with them. You can turn questions off, or only ask them after longer entries, in [Settings](#settings).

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

Topics are created automatically, so over time you may end up with near-duplicates ("Morning runs" and "Running") or topics that belong under another. Press **Tidy up** on the Topics screen and then **Review my topics**. Daybook looks at the whole index and suggests changes.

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

Claude (or your local model) searches and reads your entries, topics, to-dos and rollups to answer. Every claim links back to the entry it came from: click a date to open that entry at the exact sentence. Chats are saved in the list on the left. You can **Pin** the ones you want to keep handy, or **Move to Trash** the ones you don't.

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

**Rollups** are summaries of a week or a month. With Claude, each one is a request billed to your key, so Daybook only writes them when you ask:

- **Write a rollup** offers last week, this week so far, last month and this month so far, each with how many entries it covers and roughly what it will cost. A period that already has a rollup says **Written** and opens it. **Pick dates…** covers any range.
- Before anything is sent, Daybook asks you to confirm, with the entry count and the cost estimate.
- **Write automatically** turns on a schedule if you want one: weekly (Sunday at 8 PM), monthly (on the 1st), daily (9 PM). All three are off until you tick them. A scheduled rollup is skipped when there are no entries in the period.

![A weekly rollup, with the quick periods, their costs and the schedule on the left](docs/screenshots/rollups.png)

![Confirming a rollup: one entry, about 3¢ to 10¢](docs/screenshots/rollup-confirm.png)

The estimate is a range, because it depends on how long Claude's write-up turns out. It uses the model chosen for rollups in **Settings → Claude models**. With a local model there's no cost, so none is shown.

Each rollup has the period in short, a note per topic, mood by day (or by week, in a monthly one), to-dos started and finished, and threads to carry forward. **Ask about this week** opens a chat about that period. **Rewrite** writes it again, for example after you've edited entries; it shows the cost first, and the earlier version goes to Trash.

### Trash

Deleting an entry, chat, to-do or rollup moves it to **Trash** (at the bottom of the sidebar). Nothing in Trash is deleted on its own.

![Trash with a to-do and an entry, each with Restore and Delete for good](docs/screenshots/trash.png)

**Restore** puts something back as it was. **Delete for good** and **Empty Trash…** are the only ways to permanently delete your content. Both ask first, name exactly what will be deleted, and say it can't be undone. Deleting an entry for good also deletes its transcript, audio, to-dos and follow-up answers.

### Backup and restore

Backups are off until you choose a folder in **Settings → Backup**, such as an external drive, a NAS or a cloud-synced folder.

![Backup settings: a folder, every week, keep the newest 10, include recordings, and one backup with Restore](docs/screenshots/backup.png)

- **Back up now** saves your whole journal as one zip file named like `Daybook backup 2026-12-14 1428.zip`: the database, your notes, settings and, if you like, recordings. Your API key and any local model aren't included.
- **Back up automatically** every day or every week, while Daybook is open.
- **Keep** every backup (the default), or only the newest few. Only Daybook's own backup files are ever removed from the folder.
- The backup is made from a consistent snapshot, so it's safe to back up while Daybook is working.

**Restore…** on a backup asks first, then restarts Daybook to put it back. Your current journal isn't deleted: it's moved to a folder named `before restore` plus the date, inside your data folder, so you can go back to it. Daybook won't restore a file that isn't one of its backups, or one made by a newer version.

Before anything changes, the backup is unpacked into a separate folder and checked: only the journal's own files are taken from it, its database must open cleanly, and its settings are checked again. If anything fails, your journal is left exactly as it was and Settings says why. Still, only restore backups you made yourself or got from someone you trust.

There's no sync between computers: keep one journal per computer, or move it by restoring a backup on the other one.

### Shortcut and tray

**Ctrl+Alt+D** (on a Mac, **Ctrl+Option+D**) starts a recording from any app while Daybook is open, even minimized, and pressing it again stops and saves it. You'll hear a short sound each time, and while it records the tray icon turns red and the sidebar shows a **Stop and save** button. Choose a different shortcut, or turn it off, in **Settings → Recording**. If another program already uses the one you pick, Settings says so.

While Daybook is open on Windows, its icon sits in the tray (the notification area by the clock). Right-click it for **Open Daybook**, **Start recording** and **Quit Daybook**.

Closing the window quits Daybook. If you'd rather keep it running so the shortcut and scheduled backups and rollups keep working, set **When you close the window** in **Settings → Recording** to **Keep running in the tray**. Then closing only hides the window: click the tray icon to bring it back, or right-click it and choose **Quit Daybook**.

### Settings

![Settings: who writes your notes, Claude API key, microphone and shortcut](docs/screenshots/settings.png)

| Section | What you can set |
|---|---|
| **Who writes your notes** | Claude, or a model on this computer; and downloading, choosing and removing local models. See [Claude, or a model on your computer](#claude-or-a-model-on-your-computer). |
| **Claude API key** | Paste, test, replace or remove your key. Only shown when you use Claude. |
| **Recording** | Which microphone to use, the recording shortcut, and whether closing the window quits Daybook (the default) or keeps it in the tray. |
| **Transcription** | The speech model (standard or the lighter Nano), the language, and how long the model stays loaded on the GPU when idle. |
| **Topics** | How readily Daybook creates new topics instead of reusing existing ones. |
| **Follow-up questions** | Ask them, only for longer entries, or never; and whether to read them aloud. |
| **Rollups** | Points to the Rollups page, where you write them and choose a schedule. |
| **Claude models** | Which Claude model does each job (fixing names, understanding, topics, chat, rollups and tidy-up), and what you've used so far. Only shown when you use Claude. |
| **Storage** | Open the data folder, open Trash, and choose how long audio is kept (14 days to a year). |
| **Backup** | Backup folder, schedule, how many to keep, whether to include audio, and restoring. See [Backup and restore](#backup-and-restore). |
| **Vocabulary** | Names and terms that tend to be misheard, with what they sound like. People, places and projects from your topics are included automatically. |

## Your data and privacy

Everything is in a `Daybook` folder in your home folder (`%USERPROFILE%\Daybook` on Windows, `~/Daybook` on a Mac), outside this folder:

| In the folder | What's in it |
|---|---|
| `daybook.db` | Entries, transcripts, topics, to-dos, chats, rollups (SQLite) |
| `audio\` | Recordings. Each one is deleted automatically when it reaches the age you chose (60 days by default). |
| `notes\` | A Markdown copy of every entry and topic, with links between them. You can open it as an [Obsidian](https://obsidian.md) vault. |
| `settings.json` | Your settings (not the API key) |
| `logs\` | App logs, for troubleshooting |
| `local-ai\` | The local model and llama.cpp. Only there if you chose **On this computer**. |

- **If you use a local model:** nothing goes to Claude, even if an API key is saved.
- **If you use Claude, what goes to it:** transcript text, your follow-up answers, and the topic and to-do lists needed to file an entry. Chat questions, and the entries Chat reads to answer them. Audio never leaves your computer.
- **What stays local:** audio, transcription, and the search model that finds entries by meaning.
- **Deletion:** audio expires as above. Nothing else is ever deleted unless you delete it, and deleting always goes through [Trash](#trash) first.
- **Backups** go only where you point them. If that's a cloud-synced folder, the backup (and so your journal) is stored with that service too.
- **Not encrypted by Daybook.** Your journal and backups are ordinary files. Turn on BitLocker (Windows) or FileVault (Mac) so they're encrypted if the computer or drive is lost.

**How Daybook protects your journal:**

- It only listens on your own computer (127.0.0.1), with a new random access token each time it starts. Requests from websites you visit are refused.
- The Daybook window only loads Daybook's own files and only talks to Daybook. Nothing in a transcript or a Claude answer can make it load something from the internet.
- Your API key is only ever sent to Anthropic's API.
- The local model also only listens on your own computer, with its own random key. Daybook starts it when needed, stops it when idle, and only runs files that match the checksums built into Daybook.
- Daybook never reads, plays or deletes a file outside its data folder, even if its database says to.
- Chat can read your journal but can't change or delete anything.

To report a security problem, see [SECURITY.md](SECURITY.md).

To keep the journal somewhere else, set the `DAYBOOK_DATA_DIR` environment variable to another folder.

## What it costs

Daybook itself is free, and so is using a local model. Claude use is billed to your API key's account:

- Each entry takes a few calls (fixing names, understanding and filing), plus one more if you answer follow-up questions.
- Chat costs depend on how much it reads to answer.
- A rollup is one request, usually a few cents; Daybook shows the estimate before writing one. None are written unless you ask or turn on a schedule.

**Settings → Claude models** shows what you've used, by task. To spend less, choose a smaller model for some jobs there.

## Troubleshooting

- **Entries say they're waiting for a key.** Add your key in Settings. Waiting entries finish on their own afterwards.
- **Entries say the local model isn't downloaded.** Download one under **Settings → Who writes your notes**, or switch to Claude there.
- **The local model is slow, or runs out of memory.** Choose a smaller one in Settings. Games and other apps use the same GPU memory; closing them helps.
- **Transcription is slow.** Without an NVIDIA GPU it runs on the CPU. The Nano model (**Settings → Transcription**) is faster.
- **The wrong microphone is used.** Pick one in **Settings → Recording**.
- **The shortcut doesn't work.** **Settings → Recording** shows why: another program may already use it (pick another), or on a Mac Daybook needs Accessibility permission. The shortcut only works in the Daybook window, not when you open Daybook in a browser.
- **I closed Daybook but it's still running.** **When you close the window** in Settings is set to **Keep running in the tray**. Right-click the tray icon and choose **Quit Daybook**, or set it back to **Quit Daybook**.
- **The shortcut does nothing after I close the window.** Closing quits Daybook, so the shortcut stops too. To keep it working, choose **Keep running in the tray** under **When you close the window**.
- **A name keeps coming out wrong.** Add it under **Settings → Vocabulary** with what it sounds like, or fix it once in an entry and accept the offer to remember it.
- **Something else went wrong.** The `logs` folder in your data folder has details. An entry that failed shows what went wrong and a **Retry** button.

## Development

```powershell
uv sync                              # Python environment, including test tools
uv run pytest                        # backend tests
uv run ruff check src tests scripts  # lint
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

GitHub runs the same tests and lint on Windows and macOS for every push, builds the UI, and runs `install.sh` on a Mac ([Checks](.github/workflows/checks.yml)). To also transcribe a sample on a Mac, run the workflow by hand from the Actions tab with **speech** ticked.

### Demo data and screenshots

`scripts/demo_data.py` fills an empty folder with a made-up journal: 20 entries over seven weeks, with topics, to-dos, follow-up questions, a chat, rollups, tidy-up suggestions, something in Trash, and one backup in a folder next to it. Its settings point Claude at an address that doesn't answer, so the demo never calls the API.

```powershell
uv run python scripts/demo_data.py C:\Temp\daybook-demo
$env:DAYBOOK_DATA_DIR = 'C:\Temp\daybook-demo'; $env:DAYBOOK_DEV_TOKEN = 'dev'
uv run daybook --browser --port 8766
```

With that running, `scripts/screenshots.mjs` captures the README screenshots with headless Chrome or Edge (Node 22 or later, no packages). It replaces the API key hint, the data folder and the backup folder in what the page shows. It also simulates the recording screen, so the microphone is never used, and keeps the page from reading questions aloud.

```powershell
node scripts/screenshots.mjs http://127.0.0.1:8766 dev docs/screenshots
```

### Layout

| Path | Purpose |
|---|---|
| `src/daybook/app.py` | Entry point: starts the local server, background jobs and the app window |
| `src/daybook/desktop.py` | Recording shortcut, tray icon and the optional closing to the tray |
| `src/daybook/api.py` | HTTP API (127.0.0.1 only, per-launch token) |
| `src/daybook/llm.py` | Calls to Claude |
| `src/daybook/local_llm.py` | The same calls to a local model, and the choice between the two |
| `src/daybook/local_store.py` | Downloading, checking and removing local models |
| `src/daybook/pipeline.py` | Background queue: transcribe, correct, understand, file |
| `src/daybook/transcribe/` | Cohere Transcribe 2 on the GPU, plus a fake engine for tests |
| `src/daybook/devices.py` | Picks the NVIDIA GPU, the Mac's GPU or the CPU |
| `src/daybook/processing.py` | Model calls for an entry, vocabulary fixes, topic filing |
| `src/daybook/prompts.py` | Every prompt |
| `src/daybook/topics.py`, `tidy.py` | Topic index, graph, and tidy-up with undo |
| `src/daybook/search.py`, `embeddings.py` | Keyword and by-meaning search |
| `src/daybook/chat.py` | Chat: the model with tools that read your journal |
| `src/daybook/todos.py`, `followups.py`, `learn.py` | To-dos, follow-up questions, learning vocabulary from edits |
| `src/daybook/mood.py`, `rollups.py`, `pricing.py` | Mood overview, rollups, and cost estimates |
| `src/daybook/backup.py` | Backups, and restoring one at the next start |
| `src/daybook/trash.py`, `retention.py` | Trash, and the audio retention job |
| `src/daybook/mirror.py` | Markdown copy in `notes\` |
| `src/daybook/db.py` | SQLite schema and migrations |
| `frontend/src/pages/` | One file per screen |
| `scripts/` | Demo data, screenshots, icon |
| `tests/test_security.py` | Tests for the protections above |
| `install.ps1`, `install.sh` | Installers for Windows and macOS |
| `.github/workflows/checks.yml` | Tests on Windows and macOS, the Mac installer, the UI build |
| `docs/DESIGN.md` | The design, the reasons behind it, and the build phases |
