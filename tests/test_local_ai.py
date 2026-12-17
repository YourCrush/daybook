"""The "everything on this computer" option: choosing it, downloading and removing
models, and never sending anything to Claude while it's on."""

from __future__ import annotations

import hashlib
import io
import json
import re
import sys
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from conftest import run_pending, understanding, upload

from daybook import backup, local_store
from daybook.config import Paths, Settings, SettingsStore
from daybook.llm import LLMError
from daybook.local_llm import (
    Assistant,
    MarkerFilter,
    NumberedLines,
    fit_history,
    strict_schema,
    to_openai,
)
from daybook.local_store import Download, LocalAIError, LocalStore
from daybook.processing import TopicOut, Understanding, drop_mismatched_ids

FAKE_SERVER = Path(__file__).with_name("fake_llama_server.py")


class NoClaude:
    """Any use of Claude fails the test."""

    def __getattr__(self, name):
        raise AssertionError(f"Claude was used ({name}) while the local option is on")


@pytest.fixture
def local(state, tmp_path, monkeypatch):
    """The local option turned on, with a scripted stand-in for llama-server."""
    script, requests = tmp_path / "script.json", tmp_path / "requests.jsonl"
    store, server = state.local.store, state.local.server
    monkeypatch.setattr(store, "installed", lambda key: True)
    monkeypatch.setattr(store, "server_path", lambda: Path(sys.executable))
    monkeypatch.setattr(
        server, "command",
        lambda exe, model, port, idle_s: [sys.executable, str(FAKE_SERVER), str(port), str(script), str(requests)],
    )
    state.settings.update({"ai": "local"})
    state.pipeline.llm = Assistant(state.settings, NoClaude(), state.local)
    state.local.answer_with = lambda *answers: script.write_text(json.dumps(answers), encoding="utf-8")
    state.local.requests = lambda: [json.loads(x) for x in requests.read_text(encoding="utf-8").splitlines()]
    yield state.local
    state.local.close()


# ---- the choice ----------------------------------------------------------------


def test_claude_stays_the_default_for_existing_installs(tmp_path):
    old = tmp_path / "settings.json"
    old.write_text(json.dumps({"microphone": "Mic", "models": {"chat": "claude-sonnet-5-5"}}), encoding="utf-8")
    s = SettingsStore(old).get()
    assert s.ai == "claude" and s.models.chat == "claude-sonnet-5-5"
    assert Settings().ai == "claude"


def test_with_claude_chosen_the_local_model_is_never_started(client, state, wav_file):
    state.fake_llm.responses["understanding"] = [understanding()]
    upload(client, wav_file)
    run_pending(state)
    assert not state.local.server.running and not state.paths.local_ai.exists()
    s = client.get("/api/status").json()
    assert s["ai"] == "claude" and s["ai_ready"] is True and s["local_ai"] is None


def test_an_entry_is_filed_without_claude(client, state, local, wav_file, monkeypatch):
    monkeypatch.setenv("LLAMA_ARG_HOST", "0.0.0.0")
    # The first answer is cut short, so it's asked for again.
    local.answer_with({"text": '{"title": "x"', "finish": "length"}, {"text": understanding().model_dump_json()})
    entry_id = upload(client, wav_file)
    run_pending(state)
    e = client.get(f"/api/entries/{entry_id}").json()
    assert e["status"] == "done", e["error"]
    assert e["title"].startswith("Northwind") and {t["name"] for t in e["topics"]} >= {"Northwind", "Priya"}
    sent = local.requests()
    assert len(sent) == 2
    body = sent[0]["body"]
    assert body["response_format"]["json_schema"]["schema"]["required"] == list(Understanding.model_fields)
    assert "north wind" in body["messages"][1]["content"]
    assert sent[0]["env"] == ["LLAMA_API_KEY"]  # settings in the environment don't reach the server
    # Nothing was billed, so nothing shows up as Claude usage.
    assert client.get("/api/usage").json() == []


def test_transcribing_takes_the_gpu_back(client, state, local, wav_file):
    local.answer_with({"text": understanding().model_dump_json()}, {"text": understanding().model_dump_json()})
    upload(client, wav_file)
    run_pending(state)
    proc = local.server._proc
    assert local.server.running
    state.pipeline.transcribe_clip(wav_file)
    assert not local.server.running and proc.poll() is not None


def test_entries_wait_for_the_model_and_never_fall_back(client, state, wav_file):
    state.settings.update({"ai": "local"})
    state.pipeline.llm = Assistant(state.settings, NoClaude(), state.local)
    entry_id = upload(client, wav_file)
    run_pending(state)
    e = client.get(f"/api/entries/{entry_id}").json()
    assert e["status"] == "needs_api_key" and "Download the local model" in e["error"] and e["transcript"]
    assert client.get("/api/status").json()["ai_ready"] is False
    # When the download finishes, waiting entries are queued again.
    assert state.local.store.on_ready() == 1


def test_errors_from_the_model_are_explained(state, local):
    local.answer_with({"error": {"code": 400, "type": "exceed_context_size_error", "message": "too many tokens"}})
    with pytest.raises(LLMError, match="too long for the local model"):
        state.pipeline.llm.structured(task="t", model="", system=[], user="x", schema=Understanding)


def test_switching_stops_the_model_and_rechecks_waiting_entries(client, state, local, wav_file):
    local.answer_with({"text": understanding().model_dump_json()})
    upload(client, wav_file)
    run_pending(state)
    assert local.server.running
    client.patch("/api/settings", json={"ai": "claude"})
    deadline = time.monotonic() + 10
    while local.server.running and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not local.server.running


def test_unreadable_settings_dont_switch_back_to_claude(tmp_path):
    f = tmp_path / "settings.json"
    f.write_text('{"ai": "local", "microphone": ', encoding="utf-8")
    assert SettingsStore(f).get().ai == "local"
    f.write_text('{"ai": "claude", "microphone": ', encoding="utf-8")
    assert SettingsStore(f).get().ai == "claude"


def test_restoring_an_older_backup_keeps_the_local_option(client, state, tmp_path):
    made = backup.create(state.db, state.paths, tmp_path / "backups")
    state.settings.update({"ai": "local", "local_model": "gemma-4-e4b"})
    root = Paths(tmp_path / "other")
    root.ensure()
    SettingsStore(root.settings).update({"ai": "local", "local_model": "gemma-4-e4b"})
    root.local_ai.mkdir()
    backup.stage_restore(root, tmp_path / "backups" / made["name"])
    assert backup.apply_pending_restore(root)
    s = SettingsStore(root.settings).get()
    assert s.ai == "local" and s.local_model == "gemma-4-e4b" and root.local_ai.exists()


def test_rollups_are_free_on_this_computer(client, state, local, wav_file):
    local.answer_with(
        {"text": understanding().model_dump_json()},
        {"text": json.dumps({"short": "A quiet day.", "by_topic": [], "mood_note": "Fine.", "going_forward": []})},
    )
    upload(client, wav_file)
    run_pending(state)
    day = state.db.one("SELECT local_date FROM entries")["local_date"]
    est = client.get(f"/api/rollups/estimate?start={day}&end={day}").json()
    assert est["local"] is True and est["low_usd"] is None and est["model"] == "gemma-4-12b"
    r = client.post("/api/rollups", json={"start": day, "end": day}).json()
    assert r["content"]["short"] == "A quiet day." and r["model"] == "gemma-4-12b"


# ---- chat ------------------------------------------------------------------------


def test_chat_cites_lines_and_can_continue_with_claude(client, state, local, wav_file):
    local.answer_with(
        {"text": understanding().model_dump_json()},
        {"tool_calls": [{"name": "search_notes", "arguments": {"query": "dentist"}}]},
        {"text": "You still need to call the dentist [2]. Nothing else [99]."},
    )
    entry_id = upload(client, wav_file)
    run_pending(state)
    chat_id = state.chat.ask(None, "What about the dentist?", background=False)["chat_id"]
    reply = client.get(f"/api/chats/{chat_id}").json()["messages"][-1]
    assert reply["status"] == "done", reply["error"]
    assert "".join(b["text"] for b in reply["display"]["blocks"]) == "You still need to call the dentist. Nothing else."
    cite = reply["display"]["blocks"][0]["citations"][0]
    shown = local.requests()[-1]["body"]["messages"][-1]
    assert shown["role"] == "tool" and f"[2] {cite['cited_text']}" in shown["content"]
    assert cite["entry_id"] == entry_id and cite["segment"] is not None

    # Switching this chat to Claude sends valid messages: no keys or markers of ours.
    class Claude:
        def stream_turn(self, *, messages, **kw):
            self.messages = messages
            return {"stop_reason": "end_turn", "content": [{"type": "text", "text": "Thursday."}], "model": "c"}

    claude = Claude()
    state.settings.update({"ai": "claude"})
    state.pipeline.llm = Assistant(state.settings, claude, state.local)
    state.chat.ask(chat_id, "When?", background=False)
    assert all(set(m) == {"role", "content"} for m in claude.messages)
    assert "[2]" not in json.dumps(claude.messages[:-1][-1])
    for block in claude.messages[1]["content"]:
        assert re.fullmatch(r"[A-Za-z0-9_-]+", block["id"])


def test_streamed_markers_are_hidden_even_when_split():
    for step in (1, 3, 50):
        got: list[str] = []
        f = MarkerFilter(got.append)
        text = "Moved to Friday [12]. See [a] and [3, 4] too [5"
        for i in range(0, len(text), step):
            f(text[i : i + step])
        f.flush()
        assert "".join(got) == "Moved to Friday. See [a] and too [5"


def test_line_numbers_are_the_same_on_every_replay():
    passage = {"type": "search_result", "source": "entry:e1:4", "title": "Mon", "content": [{"text": "a"}, {"text": "b"}]}
    later = passage | {"source": "entry:e1:5", "content": [{"text": "b"}, {"text": "c"}]}
    messages = [
        {"role": "user", "content": [{"type": "text", "text": "q"}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": [passage]}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t2", "content": [later]}]},
    ]
    lines = NumberedLines()
    out = to_openai(messages, lines)
    assert "[1] a\n[2] b" in out[1]["content"] and "[2] b\n[3] c" in out[2]["content"]
    cited = lines.cite("Yes [3].")[0]["citations"][0]
    assert cited["source"] == "entry:e1:5" and cited["start_block_index"] == 1


def test_long_chats_are_trimmed_to_fit():
    call = {"role": "assistant", "content": "", "tool_calls": [{"id": "t"}]}
    chat = [
        {"role": "user", "content": "old question"}, call, {"role": "tool", "tool_call_id": "t", "content": "x" * 5000},
        {"role": "assistant", "content": "old answer"},
        {"role": "user", "content": "new question"}, call, {"role": "tool", "tool_call_id": "t", "content": "y\n" * 1000},
    ]
    roomy = fit_history(chat, 3000)
    assert len(roomy) == 7 and roomy[2]["content"].startswith("(Left out") and roomy[-1]["content"] == "y\n" * 1000
    tight = fit_history(chat, 800)
    assert tight[0]["content"] == "new question" and len(tight[-1]["content"]) < 900
    assert chat[2]["content"] == "x" * 5000  # the saved conversation isn't changed


# ---- filing ------------------------------------------------------------------------


def test_a_wrong_topic_id_doesnt_misfile_the_entry():
    index = [{"id": 1, "name": "Northwind", "aliases": "NW project"}, {"id": 2, "name": "Gym", "aliases": None}]

    def topic(name, i):
        return TopicOut(name=name, kind="topic", existing_topic_id=i, parent=None, description="", excerpt="")

    found = [topic("Northwind migration", 1), topic("Dentist", 2), topic("NW", 1), topic("Car", 77)]
    drop_mismatched_ids(found, index)
    assert [t.existing_topic_id for t in found] == [1, None, 1, None]


def test_schema_requires_every_field():
    shape = strict_schema(Understanding)
    assert "followups" in shape["required"] and shape["$defs"]["TopicOut"]["additionalProperties"] is False
    assert "title" in shape["properties"]  # a field called title is kept


def test_the_server_is_only_reachable_from_this_computer(state):
    cmd = state.local.server.command(Path("llama-server"), "gemma-4-12b", 5000, 300)
    assert cmd[cmd.index("--host") + 1] == "127.0.0.1"
    assert {"--offline", "--no-ui", "--no-slots"} <= set(cmd)
    assert not any("key" in a for a in cmd)  # other programs can read a command line


# ---- downloading and removing --------------------------------------------------------


@pytest.fixture
def files(monkeypatch):
    """A small web server in place of Hugging Face and GitHub, and a tiny catalog."""
    weights = bytes(range(256)) * 20_000
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("build/" + ("llama-server.exe" if sys.platform == "win32" else "llama-server"), b"program")
    served = {"/model.gguf": weights, "/runtime.zip": z.getvalue()}
    log: list[tuple[str, str | None]] = []
    behavior = {"cut_after": None, "slow": False}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            data, rng = served[self.path], self.headers.get("Range")
            log.append((self.path, rng))
            start = int(rng[6:-1]) if rng else 0
            self.send_response(206 if rng else 200)
            self.send_header("Content-Length", str(len(data) - start))
            self.end_headers()
            body = data[start:]
            if self.path == "/model.gguf" and behavior["cut_after"]:
                body, behavior["cut_after"] = body[: behavior["cut_after"]], None
            for i in range(0, len(body), 200_000):
                self.wfile.write(body[i : i + 200_000])
                if behavior["slow"] and self.path == "/model.gguf":
                    time.sleep(0.2)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"

    def entry(path):
        return Download(base + path, len(served[path]), hashlib.sha256(served[path]).hexdigest())

    from dataclasses import replace

    model = replace(local_store.LOCAL_MODELS["gemma-4-12b"], file=entry("/model.gguf"))
    monkeypatch.setattr(local_store, "LOCAL_MODELS", {"gemma-4-12b": model})
    runtime = entry("/runtime.zip")
    monkeypatch.setattr(local_store, "runtime_download", lambda: runtime)
    monkeypatch.setattr(local_store, "CHUNK", 64 * 1024)
    yield type("Files", (), {"served": served, "log": log, "behavior": behavior})
    server.shutdown()


def wait(store: LocalStore) -> None:
    store._thread.join(timeout=20)
    assert not store.downloading


def test_download_resumes_checks_and_removes(tmp_path, files):
    ready = []
    store = LocalStore(tmp_path / "local-ai", on_ready=lambda: ready.append(1))
    files.behavior["cut_after"] = 1_000_000
    store.start_download("gemma-4-12b")
    wait(store)
    assert store.status()["error"] is None and store.ready("gemma-4-12b") and ready == [1]
    asked = [r for p, r in files.log if p == "/model.gguf"]
    assert asked[0] is None and 900_000 < int(asked[1][6:-1]) <= 1_000_000  # picked up where it stopped
    assert store.model_path("gemma-4-12b").read_bytes() == files.served["/model.gguf"]
    assert not list(store.root.rglob("*.part")) and not list(store.root.rglob("*.zip"))
    # Removing the only model gives everything back, llama.cpp included.
    assert store.remove("gemma-4-12b") == len(files.served["/model.gguf"])
    assert not store.root.exists()


def test_a_changed_file_is_never_used(tmp_path, files):
    files.served["/model.gguf"] = files.served["/model.gguf"][:-1] + b"!"
    store = LocalStore(tmp_path / "local-ai")
    with pytest.raises(LocalAIError, match="checksum"):
        store.install("gemma-4-12b")
    assert not store.installed("gemma-4-12b") and not list(store.root.rglob("*.gguf*"))
    files.served["/runtime.zip"] = files.served["/runtime.zip"][:-1] + b"!"
    other = LocalStore(tmp_path / "second")
    with pytest.raises(LocalAIError, match="checksum"):
        other.install("gemma-4-12b")
    assert other.server_path() is None


def test_cancelling_leaves_nothing_behind(tmp_path, files):
    files.behavior["slow"] = True
    store = LocalStore(tmp_path / "local-ai")
    store.start_download("gemma-4-12b")
    while not (store.status()["download"] or {}).get("done"):
        time.sleep(0.02)
    with pytest.raises(LocalAIError, match="already running"):
        store.start_download("gemma-4-12b")
    store.cancel()
    assert not store.downloading and not list(store.root.rglob("*.part"))
    assert store.status()["error"] is None


def test_a_full_disk_is_caught_before_downloading(tmp_path, files, monkeypatch):
    monkeypatch.setattr(local_store.shutil, "disk_usage", lambda p: type("U", (), {"free": 10**9})())
    store = LocalStore(tmp_path / "local-ai")
    with pytest.raises(LocalAIError, match="free disk space"):
        store.install("gemma-4-12b")
    assert files.log == []


def test_the_settings_screen_can_download_and_remove(client, state, files, monkeypatch):
    monkeypatch.setattr("daybook.api.LOCAL_MODELS", local_store.LOCAL_MODELS)
    assert client.post("/api/local-ai/download", json={"model": "gemma-4-12b"}).status_code == 200
    wait(state.local.store)
    info = client.get("/api/local-ai").json()
    assert info["models"][0]["installed"] and info["ai"] == "claude"  # downloading doesn't switch
    r = client.delete("/api/local-ai/models/gemma-4-12b").json()
    assert r["freed_bytes"] > 0 and not r["models"][0]["installed"]
    assert client.delete("/api/local-ai/models/other").status_code == 404
    assert client.post("/api/local-ai/download", json={"model": "other"}).status_code == 409


def test_every_download_is_pinned_and_from_its_publisher():
    for m in local_store.LOCAL_MODELS.values():
        assert re.fullmatch(r"https://huggingface\.co/google/[^/]+/resolve/[0-9a-f]{40}/[^/]+\.gguf", m.file.url)
    for d in [*local_store.RUNTIMES.values(), *(m.file for m in local_store.LOCAL_MODELS.values())]:
        assert re.fullmatch(r"[0-9a-f]{64}", d.sha256) and d.url.startswith("https://")
