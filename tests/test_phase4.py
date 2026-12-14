"""Phase 4: backup and restore, the desktop status, and recording from anywhere."""

from __future__ import annotations

import json
import zipfile

from conftest import run_pending, understanding, upload

from daybook import backup
from daybook.config import Paths


def filed_entry(client, state, wav_file) -> str:
    state.fake_llm.responses["understanding"].append(understanding())
    entry_id = upload(client, wav_file)
    run_pending(state)
    return entry_id


def test_backup_now_holds_the_whole_journal(client, state, wav_file, tmp_path):
    entry_id = filed_entry(client, state, wav_file)
    folder = tmp_path / "backups"
    # Nothing to back up to until a folder is chosen.
    assert client.post("/api/backup/run").status_code == 409
    client.patch("/api/settings", json={"backup": {"folder": str(folder)}})

    made = client.post("/api/backup/run").json()
    assert backup.NAME_RE.match(made["name"]) and made["bytes"] > 0
    with zipfile.ZipFile(folder / made["name"]) as z:
        names = set(z.namelist())
        manifest = json.loads(z.read(backup.MANIFEST))
    assert {"daybook.db", "settings.json", backup.MANIFEST} <= names
    assert any(n.startswith("notes/") for n in names) and any(n.startswith("audio/") for n in names)
    assert manifest["entries"] == 1 and manifest["includes_audio"] is True

    info = client.get("/api/backup").json()
    assert info["last_at"] and [b["name"] for b in info["backups"]] == [made["name"]]

    # Without audio, no audio files.
    client.patch("/api/settings", json={"backup": {"include_audio": False}})
    paths = state.paths
    lean = backup.create(state.db, paths, folder, include_audio=False)
    with zipfile.ZipFile(folder / lean["name"]) as z:
        assert not any(n.startswith("audio/") for n in z.namelist())
    assert entry_id


def test_keeping_a_number_only_removes_daybooks_own_backups(state, tmp_path):
    folder = tmp_path / "backups"
    folder.mkdir()
    (folder / "my notes.zip").write_text("not Daybook's")
    for stamp in ("2026-01-01 090000", "2026-01-02 090000", "2026-01-03 090000"):
        (folder / f"Daybook backup {stamp}.zip").write_text("old")
    backup.create(state.db, state.paths, folder, keep=2)
    left = sorted(p.name for p in folder.iterdir())
    assert "my notes.zip" in left
    assert [n for n in left if n.startswith("Daybook backup")][0] == "Daybook backup 2026-01-03 090000.zip"
    assert len([n for n in left if n.startswith("Daybook backup")]) == 2


def test_backups_are_off_by_default_and_only_run_when_due(state, tmp_path):
    from datetime import datetime, timedelta

    assert backup.due(state.db, state.settings) is False  # no folder, and "off"
    state.settings.update({"backup": {"folder": str(tmp_path / "b"), "every": "daily"}})
    assert backup.due(state.db, state.settings) is True
    backup.create(state.db, state.paths, tmp_path / "b")
    now = datetime.now().astimezone()
    assert backup.due(state.db, state.settings, now + timedelta(hours=23)) is False
    assert backup.due(state.db, state.settings, now + timedelta(hours=25)) is True


def test_restore_needs_confirming_and_moves_the_current_journal_aside(client, state, wav_file, tmp_path):
    filed_entry(client, state, wav_file)
    folder = tmp_path / "backups"
    client.patch("/api/settings", json={"backup": {"folder": str(folder)}})
    made = client.post("/api/backup/run").json()

    assert client.post("/api/backup/restore", json={"name": made["name"]}).status_code == 400
    assert client.post("/api/backup/restore", json={"name": "../evil.zip", "confirm": True}).status_code == 422
    r = client.post("/api/backup/restore", json={"name": made["name"], "confirm": True})
    assert r.status_code == 200 and r.json()["manifest"]["entries"] == 1
    assert client.get("/api/backup").json()["pending_restore"]
    assert client.post("/api/backup/restore/cancel").json() == {"ok": True}
    assert backup.pending_restore(state.paths) is None

    # Restore into a fresh data folder, as at the next start.
    root = tmp_path / "other"
    paths = Paths(root)
    paths.ensure()
    (root / "daybook.db").write_text("the journal that was here")
    (paths.notes / "kept.md").write_text("mine")
    backup.stage_restore(paths, folder / made["name"])
    aside = backup.apply_pending_restore(paths)
    assert aside is not None and aside.name.startswith("before restore")
    # Nothing was deleted: the previous journal is in the "before restore" folder.
    assert (aside / "daybook.db").read_text() == "the journal that was here"
    assert (aside / "notes" / "kept.md").read_text() == "mine"
    from daybook.db import Database

    restored = Database(root / "daybook.db")
    assert restored.one("SELECT count(*) AS n FROM entries")["n"] == 1
    assert backup.pending_restore(paths) is None


def test_restore_refuses_files_that_arent_daybook_backups(state, tmp_path):
    bogus = tmp_path / "Daybook backup 2026-01-01 090000.zip"
    with zipfile.ZipFile(bogus, "w") as z:
        z.writestr("something.txt", "hi")
    try:
        backup.stage_restore(state.paths, bogus)
        raise AssertionError("should have refused")
    except backup.BackupError as e:
        assert "isn't a Daybook backup" in str(e)
    newer = tmp_path / "Daybook backup 2026-01-02 090000.zip"
    with zipfile.ZipFile(newer, "w") as z:
        z.writestr(backup.MANIFEST, json.dumps({"schema_version": 999}))
        z.writestr("daybook.db", b"")
    try:
        backup.stage_restore(state.paths, newer)
        raise AssertionError("should have refused")
    except backup.BackupError as e:
        assert "newer version" in str(e)


class FakeDesktop:
    has_window = False
    can_restart = False

    def __init__(self):
        self.events: list = []

    def recording_changed(self, on: bool) -> None:
        self.events.append(("recording", on))

    def settings_changed(self) -> None:
        self.events.append(("settings",))

    def status(self) -> dict:
        return {"platform": "test", "has_window": False, "tray": False, "hotkey": "ok", "can_restart": False}


def test_desktop_hears_about_recording_and_settings(client, state, monkeypatch):
    from daybook import api as api_mod

    d = FakeDesktop()
    state.desktop = d
    assert client.get("/api/desktop").status_code == 200
    client.patch("/api/settings", json={"hotkey": "ctrl+alt+r"})
    assert ("settings",) in d.events
    assert client.patch("/api/settings", json={"hotkey": "f13"}).status_code == 422

    class FakeRecorder:
        is_recording = False
        last_error = None

        def start(self, device):
            self.is_recording = True

        def status(self):
            return {"recording": self.is_recording, "elapsed_s": 0, "level": 0, "error": None}

        def cancel(self):
            self.is_recording = False

    state.recorder = FakeRecorder()
    api_mod.start_recording(state)
    assert d.events[-1] == ("recording", True)
    client.post("/api/recording/discard")
    assert d.events[-1] == ("recording", False)


def test_new_settings_defaults():
    from daybook.config import Settings

    s = Settings()
    assert s.backup.every == "off" and s.backup.keep == 0 and s.backup.folder is None
    assert s.hotkey == "ctrl+alt+d" and not s.close_to_tray and s.speak_questions


def test_closing_the_window_quits_unless_close_to_tray_is_on(state, tmp_path):
    from daybook.config import SettingsStore
    from daybook.desktop import Desktop

    # A settings file from before the change, with the old "keep running in the
    # tray" turned on, now quits like everyone else's.
    old = tmp_path / "settings.json"
    old.write_text('{"keep_running_in_tray": true, "audio_retention_days": 30}')
    assert SettingsStore(old).get().close_to_tray is False

    class Window:
        hidden = False

        def hide(self):
            self.hidden = True

    d = Desktop(state, stop_server=lambda: None, with_window=True)
    d.window, d.tray = Window(), object()
    d._notify = lambda message: None
    assert d._on_closing() is True and not d.window.hidden  # closes, so Daybook quits

    state.settings.update({"close_to_tray": True})
    assert d._on_closing() is False and d.window.hidden  # hides to the tray instead

    d.tray = None  # no tray (a Mac, or the icon failed): always quit
    assert d._on_closing() is True
