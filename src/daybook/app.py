"""Entry point: ``uv run daybook``.

Starts the backend on a free localhost port, then opens the Daybook window
(pywebview: Microsoft Edge WebView2 on Windows, WebKit on macOS). On Windows,
closing the window can keep Daybook in the tray; quitting stops everything.

Options:
  --browser     don't open a window; print the URL to open in a browser instead
  --port N      use a fixed port (default: any free port)
"""

from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime

import uvicorn

from . import (
    __version__,
    backup,
    models,  # noqa: F401  (sets Hugging Face env quieting before imports)
)
from .api import WEB_DIR, AppState, create_app
from .chat import ChatService
from .config import Paths, SettingsStore, default_data_dir
from .db import Database, now_iso
from .ingest import IngestError, from_recording
from .llm import LLM, Usage
from .local_llm import Assistant, LocalLLM
from .local_store import LOCAL_MODELS, LocalAIError, LocalStore
from .mirror import Mirror
from .pipeline import Pipeline
from .recorder import Recorder
from .retention import start_daily
from .rollups import RollupService

log = logging.getLogger("daybook")


def capture_console(paths: Paths) -> None:
    """Started from the desktop shortcut (pythonw), there's no console: print()
    and progress bars would crash on a missing stream. Send them to a file."""
    if sys.stdout is None or sys.stderr is None:
        stream = open(paths.logs / "console.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stdout or stream
        sys.stderr = sys.stderr or stream

    def log_crash(exc_type, exc, tb) -> None:
        logging.getLogger("daybook").critical("Daybook crashed", exc_info=(exc_type, exc, tb))

    sys.excepthook = log_crash
    threading.excepthook = lambda a: log_crash(a.exc_type, a.exc_value, a.exc_traceback)


def setup_logging(paths: Paths) -> None:
    handler = logging.handlers.RotatingFileHandler(
        paths.logs / "daybook.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    # Network libraries log every request at INFO; keep only their problems.
    for noisy in ("httpx", "httpcore", "huggingface_hub", "urllib3", "filelock"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    if sys.stderr:
        root.addHandler(logging.StreamHandler())


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def single_instance_lock(paths: Paths, wait_s: float = 0):
    """Hold a lock file for the app's lifetime. Returns None if another Daybook runs.

    After a restart the old process may still be closing, so wait_s allows a grace period."""
    deadline = time.monotonic() + wait_s
    while True:
        handle = _try_lock(paths)
        if handle is not None or time.monotonic() >= deadline:
            return handle
        time.sleep(0.25)


def _try_lock(paths: Paths):
    lock_path = paths.root / ".daybook.lock"
    handle = open(lock_path, "a+")  # noqa: SIM115 - kept open on purpose
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def show_error(message: str) -> None:
    if os.name == "nt":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, "Daybook", 0x10)
    elif sys.platform == "darwin":
        script = f'display alert "Daybook" message {json.dumps(message)} as critical'
        subprocess.run(["osascript", "-e", script], check=False)
    else:
        print(message, file=sys.stderr)


def mac_app_identity() -> None:
    """Show "Daybook" and its icon in the Mac menu bar and Dock, not Python's."""
    try:
        from AppKit import NSApplication, NSImage
        from Foundation import NSBundle

        bundle = NSBundle.mainBundle()
        info = bundle.localizedInfoDictionary() or bundle.infoDictionary()
        if info is not None:
            info["CFBundleName"] = "Daybook"
        icon = WEB_DIR / "daybook-mac.png"
        if icon.exists():
            image = NSImage.alloc().initWithContentsOfFile_(str(icon))
            NSApplication.sharedApplication().setApplicationIconImage_(image)
    except Exception:
        log.debug("Couldn't set the Mac app name and icon", exc_info=True)


def build_state(paths: Paths, token: str) -> AppState:
    db = Database(paths.db)
    settings = SettingsStore(paths.settings)

    def record_usage(task: str, entry_id: str | None, u: Usage) -> None:
        with db.write() as conn:
            conn.execute(
                "INSERT INTO llm_calls(entry_id, task, model, input_tokens, output_tokens,"
                " cache_read_tokens, cache_write_tokens, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (entry_id, task, u.model, u.input_tokens, u.output_tokens,
                 u.cache_read_tokens, u.cache_write_tokens, now_iso()),
            )

    claude = LLM(lambda: settings.get().anthropic_base_url, on_usage=record_usage)
    store = LocalStore(paths.local_ai)
    local = LocalLLM(settings, store, paths.logs)
    mirror = Mirror(db, paths.notes)
    pipeline = Pipeline(db, paths, settings, Assistant(settings, claude, local), mirror, local)
    store.on_ready = pipeline.retry_waiting_for_key
    return AppState(
        paths=paths, db=db, settings=settings, pipeline=pipeline,
        recorder=Recorder(paths.tmp), mirror=mirror, chat=ChatService(db, pipeline, settings),
        token=token, rollups=RollupService(db, settings, pipeline), local=local,
    )


def recover_recordings(state: AppState) -> None:
    """Turn recordings left behind by a crash or an early exit into entries."""
    for wav in sorted(state.paths.tmp.glob("recording-*.wav")):
        try:
            started = datetime.strptime(wav.stem, "recording-%Y%m%d-%H%M%S").astimezone()
        except ValueError:
            started = datetime.fromtimestamp(wav.stat().st_mtime).astimezone()
        try:
            entry_id = from_recording(
                state.db, state.paths, wav, started, state.settings.get().audio_retention_days
            )
            log.info("Recovered unsaved recording %s as entry %s", wav.name, entry_id)
        except IngestError:
            pass
        except Exception:
            log.exception("Couldn't recover %s; leaving it in place", wav.name)


def download_models(variant: str) -> int:
    from .models import EMBEDDING_MODEL, MODELS, download

    if variant not in MODELS or variant == EMBEDDING_MODEL:
        print(f"Unknown speech model {variant!r}.")
        return 2
    for key in (variant, EMBEDDING_MODEL):
        print(f"Ready: {download(key)}")
    return 0


def download_local_ai(key: str) -> int:
    """Installer option: download a local model and turn the local option on."""
    paths = Paths(default_data_dir())
    paths.ensure()
    store = LocalStore(paths.local_ai)
    print(f"Downloading {LOCAL_MODELS[key].label} ({LOCAL_MODELS[key].file.size / 1e9:.1f} GB, only needed once)...")
    try:
        store.install(key)
    except LocalAIError as e:
        print(e)
        return 1
    SettingsStore(paths.settings).update({"ai": "local", "local_model": key})
    print("Ready. Daybook will write summaries, to-dos and answers on this computer.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="daybook", description="Daybook voice journal")
    parser.add_argument("--browser", action="store_true", help="print a URL instead of opening a window")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument(
        "--download-model", nargs="?", const="cohere-transcribe-2", metavar="VARIANT",
        help="download the speech and search models now (used by the installer), then exit",
    )
    parser.add_argument(
        "--local-ai", choices=list(LOCAL_MODELS), metavar="MODEL",
        help=f"download a local language model and use it instead of Claude, then exit ({', '.join(LOCAL_MODELS)})",
    )
    args = parser.parse_args(argv)

    if args.download_model:
        return download_models(args.download_model)
    if args.local_ai:
        return download_local_ai(args.local_ai)

    paths = Paths(default_data_dir())
    paths.ensure()
    capture_console(paths)
    lock = single_instance_lock(paths, wait_s=20 if os.environ.pop("DAYBOOK_RESTARTING", None) else 0)
    if lock is None:
        show_error("Daybook is already running. Look for it in the tray or the taskbar.")
        return 1
    setup_logging(paths)
    log.info("Daybook %s starting; data folder %s", __version__, paths.root)
    moved_to = backup.apply_pending_restore(paths)
    if moved_to:
        log.info("Restored a backup; the journal from before is in %s", moved_to)

    token = os.environ.get("DAYBOOK_DEV_TOKEN") or secrets.token_urlsafe(24)
    state = build_state(paths, token)
    state.port = args.port or free_port()
    recover_recordings(state)
    state.pipeline.start()
    start_daily(state.db, paths)
    state.rollups.start()
    backup.start_schedule(state.db, paths, state.settings)

    server = uvicorn.Server(
        uvicorn.Config(create_app(state), host="127.0.0.1", port=state.port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, name="http", daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    url = f"http://127.0.0.1:{state.port}/#token={token}"

    from .desktop import Desktop

    desktop = Desktop(state, stop_server=lambda: setattr(server, "should_exit", True), with_window=not args.browser)
    state.desktop = desktop
    desktop.start()

    try:
        if args.browser:
            print(f"Daybook is running. Open this in a browser:\n  {url}\nPress Ctrl+C to stop.")
            while thread.is_alive():
                time.sleep(0.5)
        else:
            import webview

            window = webview.create_window(
                "Daybook", url, width=1440, height=940, min_size=(960, 640),
                background_color="#EEF1F0", text_select=True,
            )
            desktop.attach_window(window)
            icon = WEB_DIR / "daybook.ico"
            if sys.platform == "win32":
                # Group the window under its own taskbar entry and icon, not Python's.
                import ctypes

                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Daybook.App")
            elif sys.platform == "darwin":
                mac_app_identity()
            webview.start(icon=str(icon) if icon.exists() else None)
    except KeyboardInterrupt:
        pass
    finally:
        log.info("Shutting down")
        desktop.stop()
        if state.local:
            state.local.close()
        state.recorder.stop()  # keeps a recording in progress as a WAV in tmp/
        server.should_exit = True
        thread.join(timeout=5)
    if desktop.restart_requested:
        lock.close()
        log.info("Restarting")
        subprocess.Popen(
            [sys.executable, "-m", "daybook.app", *(argv if argv is not None else sys.argv[1:])],
            env={**os.environ, "DAYBOOK_RESTARTING": "1"},
            close_fds=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
