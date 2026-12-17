# Daybook: design doc

*Daybook is a working name. Status: design, not yet built. Last updated 2026-12-11.*

## What it is

A personal, single-user desktop app you talk to about your day. It records you (or takes an iPhone voice memo), transcribes on your own GPU, asks a few follow-up questions, then writes an overview note for the entry and links it to the topics it covered. Over time those topics form a graph (similar to Obsidian's Graph View) that you can browse, search and chat with.

**Why:** to stop losing track of important things, personal and work alike, by getting everything noted and connected without having to organize it by hand.

## Requirements

### Must have
- **Easy setup:** one install command, then a desktop shortcut. No Docker, no manual Python install, no config files to edit.
- **Its own app window,** not a browser tab.
- **All data stored locally** in one folder. Calling the Claude API for language work is fine.
- **Two ways to capture:** record with the desk mic, or upload voice memos (iPhone `.m4a`, plus `.mp3` / `.wav`). Some entries are long end-of-day brain dumps, others are short notes during the day.
- **No live transcription.** Processing after you stop recording is fine.
- **Custom vocabulary and a correction step** for names and jargon.
- **Follow-up questions** ("talk to it"): it may ask clarifying questions, but with a hard cap so you never get stuck in a back-and-forth loop.
- **Topics emerge on their own** from what you talk about, with little oversight. There must be no sprawl of near-duplicate topics.
- **Hub-and-spoke notes:** each entry gets an overview note that links out to topic notes, and topics link to each other over time.
- **Tidy-up tool:** proposes merges and regroupings of topics and moves the notes over. Nothing is ever deleted unless you explicitly ask and confirm.
- **Chat with your notes:** plain-English questions, answered with links to the notes and topics used.
- **Search:** by keyword, tag/topic and content.
- **Rollups:** daily, weekly and monthly summaries, and summaries on demand.
- **To-dos and mood** pulled out of each entry.
- **Editing:** transcripts, summaries and tags are all editable, and corrections improve later processing.
- **Retention:** audio is kept for 60 days. Transcripts and notes are kept forever unless you explicitly delete them.
- **Mixed personal and work content.**

### Later
- Sync between computers. Phase 4 added backup and restore instead (see its decisions).

## Hardware and environment
- Built and tested on Windows 11 with an NVIDIA RTX 3080 Ti (12 GB). Blackwell cards (RTX 50 series) need a PyTorch build for CUDA 12.8 or later, which the pinned cu130 wheels are.
- macOS on Apple Silicon is supported too (see the phase 4 decisions). Linux works for development.
- Setup needs no Python, CUDA toolkit or ffmpeg installed beforehand.
- Maintained with Claude Code. Every technology choice favors mature, well-documented, actively maintained projects.

## Architecture

```
┌──────────────────────── Daybook window (pywebview + WebView2) ─────────────────────────┐
│  React + TypeScript UI                                                                  │
└───────────────▲──────────────────────────────────────────────────────────▲──────────────┘
                │ HTTP + WebSocket (localhost only)                         │
┌───────────────┴──────────────────── Python backend (FastAPI) ────────────┴──────────────┐
│  Recorder (sounddevice)    Job queue / pipeline    Chat agent (Claude + tools)           │
│  Transcriber (pluggable)   Topic engine            Retention + scheduled jobs           │
│  Embeddings (local GPU)    Search (FTS5 + vectors) Markdown mirror writer               │
└───────────────┬──────────────────────────────────────────────────────────┬──────────────┘
                │                                                           │
        Data folder (local)                                        Claude API (text only)
        daybook.db · audio/ · notes/ (Markdown)
```

### Stack

| Part | Choice | Notes |
|---|---|---|
| Python and dependency management | **uv** (Astral) | Installs Python 3.12 and all packages itself. Running `uv run daybook` is the whole launch. |
| Backend | **FastAPI** + Uvicorn | Bound to `127.0.0.1` only. |
| App window | **pywebview** | A native window using Microsoft Edge WebView2, which ships with Windows 11. Closing the window stops the backend. |
| UI | **React + TypeScript + Vite**, Tailwind CSS | Built to static files that the backend serves. Node is needed only for development, not for running the app. |
| Graph view | **d3-force + SVG** | Accessible nodes; fine at hundreds of topics (see phase 2 decisions). |
| Database | **SQLite** | FTS5 for keyword search; vectors as BLOBs searched with numpy. A single file. |
| Audio decoding | **PyAV** | Bundles FFmpeg libraries, so there's no separate ffmpeg install. Handles iPhone `.m4a`. |
| Recording | **sounddevice** (PortAudio) | Recording happens in the backend rather than the WebView. That avoids WebView mic-permission quirks and makes a global hotkey possible later. |
| Transcription | **Cohere Transcribe 2 (2B)** via Hugging Face Transformers, on the GPU | See below. |
| Embeddings | **Qwen3-Embedding-0.6B** on the local GPU | Apache-2.0, small, strong on retrieval benchmarks. |
| Language model | **Claude API** (Anthropic Python SDK) | Correction, summaries, tagging, follow-ups, chat, rollups and tidy-up. Or a local Gemma 4 model through llama.cpp, if you choose it. Claude model per task is configurable. Uses prompt caching for the vocabulary list and topic index. |

### Transcription

- **Default engine:** `CohereLabs/cohere-transcribe-2.0` (2B parameters, Apache 2.0). About 4 GB of GPU memory in BF16. Released 2026-12-07.
  - Needs `transformers>=5.27.0` and Python 3.11+.
  - Splits audio longer than 35 s at quiet points automatically.
  - Word-level timestamps let you click a sentence to play that moment.
  - Use `transcript_mode="clean"` for notes, and store verbatim if it's cheap to produce.
- **Known limits:** no custom vocabulary or prompting, and no speaker labels. Windows support for the official route isn't stated, because the model is very new.
- **Pluggable:** a `Transcriber` interface with fallbacks ready: NVIDIA Parakeet (TDT 0.6B v3) or Whisper large-v3 via faster-whisper. The engine is chosen in settings.
- **Model lifecycle:** load on demand, unload after a few minutes idle so the GPU is free for games and other work.

### Custom vocabulary (correction step)

The model can't be biased toward custom words, so vocabulary is handled after transcription:

1. **Vocabulary list:** each term has optional "sounds like" spellings and a short note (for example *Kubernetes*, *Priya (coworker)*, *Northwind (client)*).
2. **Correction pass:** Claude gets the raw transcript plus the vocabulary list and fixes misheard terms only. It does not reword anything. The raw transcript is kept, so the correction can be diffed and undone.
3. **Learning from edits:** when you edit a transcript by hand, the app spots the substitution and offers to add it to the vocabulary list.

## Processing pipeline

Each entry moves through these states, shown live in the UI. Any step can be retried.

1. **Captured:** audio saved to `audio/YYYY/MM/<entry-id>.<ext>`, with an expiry 60 days out.
2. **Transcribed:** local GPU.
3. **Corrected:** vocabulary pass.
4. **Follow-ups (optional):** Claude decides whether anything is worth asking about.
   - At most 3 questions, one round only.
   - "Skip" and "That's all" are always available.
   - Answers are recorded or typed, then transcribed and attached to the entry.
   - Off, on, or "only for long entries" in settings.
5. **Understood:** one structured Claude call returns:
   - title, summary, and key points
   - mood: valence −2…+2, plus a short label like "drained but satisfied"
   - to-dos: text, optional due date, linked topic
   - candidate topics, each with the excerpt and timestamps that mention it
   - people mentioned (people are topics too, of kind `person`)
6. **Filed:** the topic engine (below) links the entry to existing topics or new ones.
7. **Indexed:** embeddings and full-text index, then the Markdown mirror is written.

## Topic engine

This keeps the topic graph growing without sprawling.

- **Topic:** name, short description, optional parent topic, aliases, kind (`topic` / `person` / `place` / `project`), embedding, and a running summary that Claude updates as new mentions arrive.
- **Matching before creating:** for each candidate topic from step 5, the app embeds it and finds the closest existing topics, aliases included. Claude then sees the candidate together with those top matches and chooses to *reuse*, *reuse and add an alias*, or *create new* (with a suggested parent). A strictness setting controls how eager it is to create.
- **Links:**
  - Entry → Topic (the spokes), with an excerpt and timestamps.
  - Topic ↔ Topic, weighted by how often they come up together, plus explicit "related" links that Claude proposes.
  - Parent → child (the hierarchy). The hierarchy grows out of the topics; it isn't fixed in advance.

### Tidy-up

You start it from the Topics screen. Claude reviews the topic index along with usage counts and returns a list of proposals:

- **Merge** A into B. A becomes an alias of B, so future mentions route to B.
- **Rename** a topic.
- **Re-parent:** move a topic under another, or create a new parent to group several.
- **Archive** a rarely used topic. It's hidden from the graph but nothing is deleted.

You tick the proposals you want, then apply them. Every applied operation is written to an operation log with **Undo**. **Tidy-up never deletes anything.**

## Deletion and retention

- **Audio** older than 60 days is deleted by a daily job. The transcript, notes and timestamps stay.
- **Everything else:** deleting an entry, topic or chat moves it to **Trash** first. Emptying Trash, or deleting from it, asks for explicit confirmation that names what will be deleted and says it can't be undone.
- **Nothing** is ever deleted automatically except expired audio.

## Chat

- Claude runs with tools over your data:
  - `search_notes`: keyword plus semantic, with filters for date, topic and mood
  - `get_entry`, `get_topic`
  - `list_todos`
  - `get_mood_series`
  - `list_rollups`
- Answers cite their sources as clickable chips that open the note at the quoted line.
- Chats are saved, and can be pinned or deleted (through Trash).
- **Generate on demand:** "Summarize everything about Project X since September", "What did I tell myself I'd do this week?" The result can be saved as a note.

## Rollups
- Daily, weekly and monthly, written when you ask, with the cost shown first. A schedule is optional and off by default.
- Each covers what happened, progress by topic, open and closed to-dos, mood trend, and anything recurring or unresolved.
- Stored as notes and linked to the entries they summarize.

## Data and storage

- **Data folder:** `%USERPROFILE%\Daybook` by default; the location is configurable.
  - `daybook.db`: SQLite, the source of truth.
  - `audio/`: recordings, expiring after 60 days.
  - `notes/`: a one-way **Markdown mirror** with Obsidian-style links (`[[Topic]]`). Notes stay readable without the app, and the folder opens as an Obsidian vault.
  - `trash/`, `logs/`.
- **Main tables:**
  - `entries`, `entry_segments` (transcript with word timings), `followups`
  - `topics`, `topic_aliases`, `entry_topics`, `topic_links`
  - `todos`, `vocabulary`, `rollups`
  - `chats`, `chat_messages`
  - `operations` (undo log), `jobs`
- **Privacy:** audio never leaves the machine. With Claude, transcript text goes to the Claude API for processing and chat; nothing else leaves the machine. With the local option, no journal content leaves it.
- **API key:** entered in Settings and stored with Windows Credential Manager (via `keyring`), not in a plain file.
- **Backup (later):** the whole app state is one folder, so backup can start as a scheduled copy or zip to a location you choose (OneDrive, NAS, external drive).

## Setup (target experience)

1. Run one command in PowerShell to install uv:
   ```powershell
   winget install astral-sh.uv
   ```
2. Run Daybook's installer script once. It creates the desktop shortcut and downloads the transcription model (about 4 GB).
3. Open Daybook from the shortcut, paste your Claude API key, choose a microphone, and you're done.

## Screens

Every screen in the table below was mocked up before it was built.

**Visual direction in the mockups:**
- Cool mist ground (`#EEF1F0`), white panels, deep slate ink (`#18242B`), and one cobalt accent (`#2443C8`) for recording and primary actions.
- Literata (a serif designed for long reading on screens) for anything you said or wrote: transcripts, summaries, titles. Hanken Grotesk for the interface.
- Mood is a five-step blue-grey-orange scale: `#24508F` `#4F86DA` `#A3ABAF` `#E8913A` `#A84E0C`. It passed a colorblind-safety check, except that the grey midpoint is low-saturation on purpose. In charts, mood is also shown by vertical position, and there's a table view, so color is never the only cue.
- Mood chart: one dot per entry plus a 7-day average line, with hover tooltips.
- **Behaviors the mockups added, to keep in the build:**
  - Search has a "Words and meaning" / "Exact words only" toggle, and each result says whether it matched the word or a similar meaning.
  - To-dos: when a later entry says something is done ("I finally sent Priya the checklist"), Daybook asks whether to tick it off. It never ticks one off on its own.
  - Settings has:
    - a Claude model chosen per task
    - a "free GPU memory after 5 minutes" option
    - a slider from "prefer existing topics" to "create new ones freely"
    - a reminder when there are 10 or more tidy-up suggestions
    - a schedule for each kind of rollup
    - "Empty Trash…" with confirmation
- The signature element is the "Your day so far" ribbon on Today: each entry is drawn as its waveform at the time you recorded it, colored by mood.

| Screen | Purpose |
|---|---|
| **Today** (home) | Big record button, upload drop zone, today's entries, open to-dos, processing status. |
| **Entry** | Overview note: summary, mood, to-dos, linked topics. Transcript with click-to-play audio, edit mode, follow-up Q&A. |
| **Follow-up** | Shown after recording: up to 3 questions, answered by voice or typing, with Skip / That's all. |
| **Topics** | Topic tree, or graph view. A topic page has its running summary, all mentions with excerpts, related topics and parent/children. |
| **Search** | Keyword plus semantic search, with filters (date, topic, mood, has to-dos). |
| **Chat** | Questions about your notes, with cited sources. |
| **To-dos** | Every extracted to-do, grouped by topic or date, each linked to the entry it came from. |
| **Mood** | Mood over time, with entries attached to each point. |
| **Rollups** | Weekly and monthly summaries. |
| **Tidy up** | The proposal list with checkboxes, apply, and undo history. |
| **Settings** | API key, microphone, shortcut, closing to the tray, transcription engine, follow-up behavior, retention, backup, vocabulary, data folder. |

## Build phases
1. **Core loop:**
   - Setup and app window, record and upload, transcribe, vocabulary correction.
   - Summarize and extract, topic engine (basic), store.
   - Today and Entry screens, Markdown mirror.
2. **Finding things:** topic tree and graph, search (FTS + semantic), chat with citations.
3. **Extras:** follow-ups, to-do and mood screens, rollups, tidy-up with undo, learning from edits, Trash.
4. **Desktop and Mac:** backup and restore, global hotkey, tray icon, spoken follow-ups, macOS support, manual rollups with cost estimates, CI on Windows and macOS.

### Decisions made while building phase 1
- **Transcribe 2 works on Windows.** It runs through transformers 5.27 in bf16, using about 4.5 GB of GPU memory. On the 3080 Ti, a 28-second clip takes about 1 second once the model is loaded. Parakeet isn't needed.
- **PyTorch is pinned to 2.11 (CUDA 13.0 wheels).** Word timestamps need torchaudio, and torchaudio's last release is 2.11. The cu130 wheels bundle their own CUDA libraries, support both the 3080 Ti and the 5080, and need no system CUDA.
- **Embeddings wait for phase 2.** For now, topic matching sends Claude the full topic index (id, name, kind, parent, aliases, description). That stays cheap with prompt caching until there are a few hundred topics. Embeddings arrive with semantic search.
- **Recordings are saved as Ogg/Opus at 32 kbps.** That's about 15 MB per hour, versus 115 MB for WAV. Uploads are kept in their original format.
- **Local API security.** The server listens only on 127.0.0.1 on a random port. Every request needs a per-launch token, and the Host header must be 127.0.0.1 or localhost to block DNS rebinding.
- **Claude calls** use structured outputs, with the server-side refusal fallback enabled. Both tasks default to Claude Opus 5.5: vocabulary correction at low effort, summarizing and filing at medium. Each task's model can be changed in Settings, and every call's token usage is logged and shown there.
- **Processing resumes on its own.** Each entry's next step is worked out from what it already has. A crash, a missing API key or a failed step resumes or retries from that step without redoing the earlier ones.

### Decisions made while building phase 2
- **Embedding model: Qwen3-Embedding-0.6B** (Apache-2.0, ungated, 1.2 GB, about 1.5 GB of GPU memory in fp16). It loads on first use and unloads after the same idle time as the speech model. Jina v5 small was ruled out by its non-commercial license, and EmbeddingGemma because it's gated.
- **Models are pinned to exact Hugging Face revisions** and load from the local cache first. A new upload on the Hub can no longer trigger a surprise 4 GB download at launch. Upgrading a model is a deliberate change to `models.py`.
- **Vectors live in SQLite as plain BLOBs, searched with numpy in memory, not sqlite-vec.** At journal scale (tens of thousands of passages), a brute-force dot product takes milliseconds. This avoids a native extension that would complicate setup.
- **Search is hybrid.** Word search (FTS5 with stemming) over transcript lines, titles and summaries is merged with meaning search over passages (the summary, plus runs of about 600 characters of transcript) by reciprocal-rank fusion. Entries containing every typed word rank first. Each result is labelled "Matches the word" or "Similar meaning" and opens at the matching line. "Exact words only" turns meaning search off and requires every word.
- **A topic's counts and mentions include its sub-topics.** Health covers Gym and Dentist even when no entry names Health itself.
- **Graph: d3-force layout drawn as SVG, not sigma.js.** Topic counts will stay in the hundreds, and SVG nodes can be real buttons for keyboard and screen-reader use. The layout is computed once per data change, then drawn statically, so nothing drifts while you read it.
- **Topic summaries are written on demand.** Opening a topic whose mentions changed since its last summary asks Claude for a new one (low effort, about half a cent). Topics with a single mention don't get one.
- **Chat uses Claude's search-result citations.** Each passage Claude reads is a `search_result` block whose source names the entry and line, so every citation points to an exact transcript line. Chat is a manual tool loop: search_notes, get_entry, get_topic, list_topics, list_todos and get_mood_series, at most 10 rounds. Turns are stored exactly as returned and replayed unchanged.

### Decisions made while building phase 3
- **To-dos: the checkbox ticks, the text opens an editor.** You can add notes, a due date and a topic, or add a to-do by hand. A to-do you've edited, noted or ticked off survives re-filing the entry. Untouched ones are replaced by the new list.
- **"Sounds done?" never ticks anything.** When a later entry sounds like it finished an open to-do, the understanding step returns the to-do's id and a quote. The UI asks; you decide.
- **Follow-ups are one round per entry, up to three questions,** asked in the same Claude call as understanding (no extra cost). Answers, typed or spoken, are added to the entry, and it's understood again with them. A setting turns them off or limits them to entries of three minutes or more. Spoken answers are transcribed locally and the clip is deleted right away.
- **Re-filing keeps the old summary until the new one succeeds.** A failed Claude call no longer leaves an entry without a title.
- **Learning from edits is an offer, not a rule.** After a transcript edit, word-level substitutions of up to four words are offered as vocabulary. Nothing is added until you accept.
- **Rollups are written by a background thread** (checked every 15 minutes). They skip periods with no entries and wait 6 hours after a failure. Weekly runs Monday to Sunday, written Sunday 8 PM; monthly covers the previous month. Rewriting keeps the old version in Trash.
- **Tidy-up undo is exact, not a snapshot.** Each applied change records precisely what it moved (entry links, to-dos, child topics, alternate names, link weights), and undo reverses only that. A merged topic is kept with `merged_into` set, and filing follows that pointer, so the old name keeps landing in the right place. Archived topics come back when mentioned again.
- **Permanent deletion happens only in Trash, only on confirmation**, and the API refuses it without an explicit `confirm`. To-dos hidden by re-filing aren't shown in Trash, since you didn't delete them.
- **The topic graph can be arranged by hand.** Dragged positions are pinned and saved as your layout (in the database, not the browser). New topics settle around the pinned ones. The collision radius allows for each topic's label so names don't overlap.
- **The README's screenshots come from a scripted demo journal** (`scripts/demo_data.py`, `scripts/screenshots.mjs`). They never use real entries or show the real API key.

### Decisions made while building phase 4
- **Rollups are off until you turn them on.** Each one is a billed Claude request, so nothing is written on a schedule by default. The Rollups page offers last week, this week so far, last month and this month so far, each with its entry count and a cost range. Every write, and every rewrite, confirms the cost first. The estimate counts the prompt at about 3 characters per token and assumes 1,500 to 5,000 output tokens, priced from a small table in `pricing.py`. A quick period that already has a rollup opens it rather than writing a duplicate.
- **Backup, not sync.** Syncing a SQLite database through a cloud folder risks corrupting it and needs conflict handling for little gain with one user. A backup is a single zip: a snapshot taken with SQLite's backup API (safe while the app is writing), notes, settings, and optionally audio (stored without recompression). It's written as `.partial` and renamed, so a half-written file never looks like a backup. The API key stays in the credential store and isn't included.
- **Backups are kept unless you say otherwise.** The default is to keep every backup. "Keep the newest N" only ever removes files matching Daybook's own naming pattern in that folder.
- **Restore never deletes the current journal.** It's staged, then applied at the next start, before the database opens: the current database, settings, notes and audio are moved to `before restore <date>` in the data folder, and the backup is unpacked (with a path check on every file). Daybook restarts itself to do it. Backups from a newer schema, or files that aren't Daybook backups, are refused.
- **Global hotkey: RegisterHotKey on Windows, pynput on macOS.** RegisterHotKey reports a shortcut another program already holds, and Settings shows that. The default is Ctrl+Alt+D: Ctrl+Shift+Space was taken on the development machine. On a Mac it stays Ctrl+Option+D, since Cmd+Option+D hides the Dock, and it needs Accessibility permission. The hotkey and tray only start with the app window, never in browser mode, so a development session can't grab a system-wide key or the microphone.
- **A tray icon on Windows** (pystray) while Daybook runs: a menu offers Open, Start/Stop recording and Quit, and the icon turns red while recording. A short system sound confirms each start and stop.
- **Closing the window quits Daybook.** Hiding to the tray instead is a setting (`close_to_tray`, off by default), for people who want the shortcut and scheduled jobs to keep working with the window closed. It first shipped the other way round (`keep_running_in_tray`, on by default); that key is now ignored, so everyone starts from quitting.
- **Follow-up questions are read aloud by the window's own speech synthesis** (Web Speech API, preferring a local voice in your language). No extra model, nothing sent anywhere. Speech stops when you start answering by voice, so the question isn't recorded.
- **macOS uses the Apple GPU through PyTorch's MPS backend**, fp16 for embeddings and bf16 for speech when the Mac supports it. If an operation fails on MPS, that recording is retried on the CPU and the model stays on the CPU until it unloads. `DAYBOOK_DEVICE=cpu` forces the CPU. `install.sh` builds a small app bundle in `~/Applications` with a microphone usage description.
- **CI runs on GitHub Actions** (the repository is public): ruff and pytest on Windows and macOS, `install.sh` on a Mac, and the UI type check and build. A manual run also transcribes a sample spoken with the Mac's `say` command, to check speech on a Mac CPU. The Mac build has only been checked this way, not used day to day.

### Security review (December 2026)
A review of the whole app after phase 4 found no way in from outside, and four things to tighten. All four are fixed and covered by `tests/test_security.py`.
- **The Claude address only accepts Anthropic's API or this computer.** The API key goes with every request, so `anthropic_base_url` can't be pointed anywhere else, whether through the settings API, a hand-edited `settings.json` or one inside a restored backup. A local address stays allowed so the demo and tests can point at a dead port.
- **Paths from the database are contained.** Audio and note paths are resolved and must stay inside `audio/` (with an audio extension) or `notes/` (`.md`) before Daybook serves, transcribes or deletes them. A tampered database can't make the expiry job or Trash delete other files.
- **The window can't reach the internet.** Every response carries a content security policy (`default-src 'self'`, images only from Daybook, `connect-src 'self'`), sent as a header so the Vite dev server is unaffected. Chat shows an image in an answer as its description instead of loading it, which closes a way for planted text in a transcript to send journal content out through an image address.
- **Only Daybook's own page can call the API.** Requests a browser marks as cross-site or same-site (`Sec-Fetch-Site`) are refused, and the token is only accepted in a URL for audio playback, which can't send headers. This matters most for the developer setup, where the token is the fixed `dev`.
- **Restoring is staged and reversible.** A backup is treated as untrusted: only the database, settings, `notes/` and `audio/` are taken from it; the database must pass `PRAGMA quick_check`; settings are re-validated. Only then is the current journal moved aside, and if moving files fails partway, it's put back. A failed restore leaves a note that Settings shows.
- **The repository:** actions are pinned to exact commits, Dependabot keeps them and the dependencies current, and `SECURITY.md` explains how to report a problem privately.

### The local option (December 2026)
**Status: in testing.** The automated tests use a stand-in for llama.cpp's server. It hasn't run with the real program and models yet.

Some people want nothing to leave their computer. They can choose a local model instead of Claude; Claude stays the default and the better writer.
- **One interface, two engines.** Every model call already went through two methods, `structured` (a JSON answer in a fixed shape) and `stream_turn` (a chat turn with tools). `local_llm.py` implements both on llama.cpp's server, and `Assistant` sends each call to the engine in settings. Prompts, filing, chat tools and rollups are shared.
- **No fallback between them, in either direction.** A problem with the local model shows as an error or makes entries wait, so text someone meant to keep local never goes to Claude. For the same reason, restoring an older backup keeps the local choice, and an unreadable `settings.json` that said "local" doesn't fall back to Claude.
- **llama.cpp's server as a separate program**, not a Python binding: official prebuilt downloads for each system, no compiler, no second CUDA install, and a crash can't take Daybook down. Windows and Linux use the Vulkan build (any GPU brand, with the driver that's already there); Macs use Metal.
- **Gemma 4, Google's own quantized files**: Apache 2.0, one file per model, no account needed. Three sizes cover a laptop to a 24 GB GPU. The catalog is fixed. Each file is pinned to a revision and a SHA-256 in `local_store.py`, so updating a model is a code change.
- **Files are downloaded by Daybook itself**, to `local-ai` in the data folder, only when asked. They resume after an interruption, are checked before use, and are left out of backups. Removing the last model deletes the folder.
- **Contained like the rest of the app.** The server listens on 127.0.0.1 on a free port with a random key per start, in offline mode, without its web page. `LLAMA_*` variables from the environment are dropped, so they can't change where it listens. On Windows a job object stops it if Daybook crashes.
- **One model on the GPU at a time.** Speech, search and the language model share one lock, and the language model stops before the speech model loads.
- **Citations are numbered lines.** The local model has no citation feature, so passages are numbered and it writes `[12]`. Daybook removes the markers while streaming and turns them into the same links. Numbers that don't exist are dropped.
- **Guard against wrong topic numbers.** A smaller model sometimes picks an existing topic's number that doesn't match the name it wrote. With a local model, that number is ignored unless the names agree.

## Open questions
- **Name:** "Daybook" is a placeholder.
- **Claude model per task, and cost:** to estimate once the prompts exist.
