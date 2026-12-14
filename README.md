# Daybook

A private voice journal for Windows. You talk about your day. Daybook transcribes it on your own GPU, then uses Claude to fix names, summarize, pick out to-dos and mood, and file each entry under topics that grow as you use it.

The design, the reasons behind it, and the build phases are in [docs/DESIGN.md](docs/DESIGN.md).

## Setup

You need Windows 10 or 11, an NVIDIA GPU with about 5 GB free memory (it also runs on the CPU, slowly), and a Claude API key.

1. Download or clone this folder.
2. Right-click `install.ps1` and choose **Run with PowerShell**, or run:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   ```

   This installs [uv](https://docs.astral.sh/uv/) if needed, creates a private Python environment in `.venv`, downloads the speech and search models (about 5.5 GB, once), and adds **Daybook** to your desktop. You don't need admin rights. It doesn't change system Python, CUDA, drivers, WSL or Docker.
3. Open Daybook. In **Settings**, paste your Claude API key. It is stored in Windows Credential Manager, not in a file.

Options: `-NoShortcut` skips the desktop shortcut. `-SkipModel` waits until the first recording to download the model. `-Model cohere-transcribe-2-nano` picks the smaller model.

## Where your data lives

Everything is in `%USERPROFILE%\Daybook`, outside this folder:

| Folder | What's in it |
|---|---|
| `daybook.db` | Entries, transcripts, topics, to-dos (SQLite) |
| `audio\` | Recordings, deleted automatically after 60 days |
| `notes\` | A Markdown copy of every entry and topic. You can open it as an Obsidian vault. |
| `logs\` | App logs |

Transcripts and notes are kept until you delete them. Deleting an entry moves it to the Trash first. Set `DAYBOOK_DATA_DIR` to use a different folder.

Only transcript text goes to Claude. Audio never leaves your computer.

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

### Layout

| Path | Purpose |
|---|---|
| `src/daybook/app.py` | Entry point: starts the local server and the app window |
| `src/daybook/api.py` | HTTP API (127.0.0.1 only, per-launch token) |
| `src/daybook/pipeline.py` | Background queue: transcribe, correct, understand, file |
| `src/daybook/transcribe/` | Cohere Transcribe 2 on the GPU, plus a fake engine for tests |
| `src/daybook/processing.py` | Claude calls, vocabulary fixes, topic filing |
| `src/daybook/mirror.py` | Markdown copy in `notes\` |
| `src/daybook/db.py` | SQLite schema and migrations |
| `frontend/src/pages/` | Today, Entry, Topics, To-dos and Settings screens |
