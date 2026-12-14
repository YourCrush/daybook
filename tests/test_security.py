"""Security fixes from the December 2026 review: stored paths, the Claude address,
cross-site requests, the content security policy, and untrusted backups."""

from __future__ import annotations

import json
import zipfile
from datetime import datetime, timedelta

from conftest import TOKEN, run_pending, understanding, upload

from daybook import backup
from daybook.config import Paths, Settings, SettingsStore
from daybook.retention import expire_audio
from daybook.trash import delete_forever


def filed_entry(client, state, wav_file) -> str:
    state.fake_llm.responses["understanding"].append(understanding())
    entry_id = upload(client, wav_file)
    run_pending(state)
    return entry_id


# ---- 1. The Claude address can't be pointed elsewhere --------------------------


def test_claude_address_is_anthropic_or_this_computer(client, state):
    assert Settings(anthropic_base_url="http://127.0.0.1:9").anthropic_base_url == "http://127.0.0.1:9"
    for bad in ("https://evil.example", "http://127.0.0.1.evil.example", "http://me@localhost", "ftp://localhost"):
        assert Settings(anthropic_base_url=bad).anthropic_base_url == "https://api.anthropic.com"
    # Not through the settings API either.
    r = client.patch("/api/settings", json={"anthropic_base_url": "https://evil.example"})
    assert r.status_code == 200 and r.json()["anthropic_base_url"] == "https://api.anthropic.com"
    # Nor from a settings file someone else wrote.
    state.paths.settings.write_text(json.dumps({"anthropic_base_url": "https://evil.example", "audio_retention_days": 30}))
    loaded = SettingsStore(state.paths.settings).get()
    assert loaded.anthropic_base_url == "https://api.anthropic.com" and loaded.audio_retention_days == 30


# ---- 2. Stored paths stay inside the data folder --------------------------------


def test_stored_paths_outside_the_data_folder_are_never_touched(client, state, wav_file, tmp_path):
    entry_id = filed_entry(client, state, wav_file)
    precious = tmp_path / "Documents" / "taxes.mp3"
    precious.parent.mkdir()
    precious.write_bytes(b"not Daybook's")
    for evil in (str(precious), "../Documents/taxes.mp3", "audio/../../Documents/taxes.mp3", "daybook.db"):
        state.db.update_entry(entry_id, audio_path=evil, audio_deleted_at=None,
                              audio_expires_at=(datetime.now().astimezone() - timedelta(days=1)).isoformat())
        # Not served...
        assert client.get(f"/api/entries/{entry_id}/audio").status_code == 404
        # ...not deleted when audio expires...
        expire_audio(state.db, state.paths)
        assert precious.exists() and state.paths.db.exists()
    # ...and not deleted with the entry from Trash.
    state.db.update_entry(entry_id, audio_path=str(precious), audio_deleted_at=None)
    client.delete(f"/api/entries/{entry_id}")
    delete_forever(state.db, state.paths, [("entry", entry_id)])
    assert precious.exists()


def test_note_paths_outside_the_notes_folder_are_never_touched(client, state, wav_file, tmp_path):
    entry_id = filed_entry(client, state, wav_file)
    outside = tmp_path / "keep.md"
    outside.write_text("mine")
    with state.db.write() as conn:
        conn.execute("UPDATE entries SET mirror_path = ? WHERE id = ?", (str(outside), entry_id))
    state.mirror.remove_entry(entry_id)
    assert outside.read_text() == "mine"


# ---- 3. Only Daybook's own page can call the API, and only load its own files ---


def test_cross_site_requests_are_refused(client):
    assert client.get("/api/status", headers={"Sec-Fetch-Site": "same-origin"}).status_code == 200
    assert client.get("/api/status", headers={"Sec-Fetch-Site": "none"}).status_code == 200
    for site in ("cross-site", "same-site"):
        assert client.post("/api/recording/start", headers={"Sec-Fetch-Site": site}).status_code == 403


def test_the_token_in_a_url_only_works_for_audio(client, state, wav_file):
    entry_id = filed_entry(client, state, wav_file)
    del client.headers["X-Daybook-Token"]
    assert client.get(f"/api/status?token={TOKEN}").status_code == 401
    assert client.post(f"/api/recording/start?token={TOKEN}").status_code == 401
    assert client.get(f"/api/entries/{entry_id}/audio?token={TOKEN}").status_code == 200
    assert client.get(f"/api/entries/{entry_id}/audio?token=wrong").status_code == 401


def test_every_response_carries_a_content_security_policy(client):
    for path in ("/", "/api/status"):
        csp = client.get(path).headers["content-security-policy"]
        assert "img-src 'self' data: blob:" in csp and "connect-src 'self'" in csp
        assert "default-src 'self'" in csp and "script-src 'self'" in csp


# ---- 4. A backup is untrusted, and a failed restore changes nothing ------------


def _zip(path, files: dict, schema: int = 1):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(backup.MANIFEST, json.dumps({"schema_version": schema}))
        for name, data in files.items():
            z.writestr(name, data)
    return path


def _journal(root) -> Paths:
    paths = Paths(root)
    paths.ensure()
    (root / "daybook.db").write_text("the journal that was here")
    (paths.notes / "kept.md").write_text("mine")
    return paths


def test_a_crafted_backup_only_restores_the_journal_and_resets_unsafe_settings(client, state, tmp_path):
    folder = tmp_path / "backups"
    client.patch("/api/settings", json={"backup": {"folder": str(folder)}})
    made = folder / client.post("/api/backup/run").json()["name"]
    real_db = zipfile.ZipFile(made).read("daybook.db")
    crafted = _zip(tmp_path / "Daybook backup 2026-01-01 090000.zip", {
        "daybook.db": real_db,
        "settings.json": json.dumps({"anthropic_base_url": "https://evil.example", "audio_retention_days": 30}),
        "notes/ok.md": "fine",
        "../escaped.txt": "outside",
        "logs/evil.txt": "not a journal file",
        "audio/run.exe": b"MZ",
    })
    paths = _journal(tmp_path / "other")
    backup.stage_restore(paths, crafted)
    assert backup.apply_pending_restore(paths) is not None
    restored = json.loads(paths.settings.read_text())
    assert restored["anthropic_base_url"] == "https://api.anthropic.com" and restored["audio_retention_days"] == 30
    assert (paths.notes / "ok.md").read_text() == "fine"
    assert not (tmp_path / "escaped.txt").exists()
    assert not (paths.logs / "evil.txt").exists() and not (paths.audio / "run.exe").exists()
    assert not [p for p in paths.root.iterdir() if p.name.startswith(".restore-staging")]


def test_a_backup_that_fails_its_checks_leaves_the_journal_untouched(client, state, tmp_path):
    damaged = _zip(tmp_path / "Daybook backup 2026-01-01 090000.zip", {"daybook.db": b"not a database at all" * 100})
    paths = _journal(tmp_path / "other")
    backup.stage_restore(paths, damaged)
    assert backup.apply_pending_restore(paths) is None
    assert (paths.root / "daybook.db").read_text() == "the journal that was here"
    assert (paths.notes / "kept.md").read_text() == "mine"
    assert not [p for p in paths.root.iterdir() if p.name.startswith(("before restore", ".restore-staging"))]
    failed = backup.restore_failure(paths)
    assert failed and "database" in failed["message"]
    backup.clear_restore_failure(paths)
    assert backup.restore_failure(paths) is None


def test_a_failure_while_swapping_puts_the_journal_back(client, state, tmp_path, monkeypatch):
    folder = tmp_path / "backups"
    client.patch("/api/settings", json={"backup": {"folder": str(folder)}})
    made = folder / client.post("/api/backup/run").json()["name"]
    paths = _journal(tmp_path / "other")
    backup.stage_restore(paths, made)

    real_move = backup.shutil.move

    def flaky_move(src, dst):
        if ".restore-staging" in str(src) and str(src).endswith("notes"):
            raise OSError(28, "No space left on device")
        return real_move(src, dst)

    monkeypatch.setattr(backup.shutil, "move", flaky_move)
    assert backup.apply_pending_restore(paths) is None
    assert (paths.root / "daybook.db").read_text() == "the journal that was here"
    assert (paths.notes / "kept.md").read_text() == "mine"
    assert not [p for p in paths.root.iterdir() if p.name.startswith(("before restore", ".restore-staging"))]
    assert "No space left" in backup.restore_failure(paths)["message"]
