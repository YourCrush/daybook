from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from daybook import credentials
from daybook.api import create_app
from daybook.app import build_state
from daybook.config import Paths
from daybook.processing import CorrectionResult, Understanding

TOKEN = "test-token"


class FakeLLM:
    """Stands in for llm.LLM. Each task returns whatever the test queued for it."""

    def __init__(self):
        self.responses: dict[str, list] = {"correction": [], "understanding": []}
        self.calls: list[dict] = []

    def structured(self, *, task, model, system, user, schema, **kwargs):
        self.calls.append({"task": task, "model": model, "system": system, "user": user})
        queued = self.responses[task]
        if queued:
            value = queued.pop(0)
            return value if isinstance(value, schema) else schema.model_validate(value)
        if schema is CorrectionResult:
            return CorrectionResult(corrections=[])
        raise AssertionError(f"No fake response queued for {task}")

    def client(self):
        raise AssertionError("tests must not reach the real API")


@pytest.fixture
def api_key(monkeypatch):
    store = {"key": "sk-ant-test-0000000000"}
    monkeypatch.setattr(credentials, "get_api_key", lambda: store["key"])
    monkeypatch.setattr(credentials, "set_api_key", lambda k: store.__setitem__("key", k))
    monkeypatch.setattr(credentials, "clear_api_key", lambda: store.__setitem__("key", None))
    return store


@pytest.fixture
def state(tmp_path, api_key):
    paths = Paths(tmp_path / "Daybook")
    paths.ensure()
    st = build_state(paths, TOKEN)
    st.settings.update({"transcriber": "fake"})
    fake = FakeLLM()
    st.pipeline.llm = fake
    st.fake_llm = fake
    return st


@pytest.fixture
def client(state):
    app = create_app(state)
    with TestClient(app, base_url="http://127.0.0.1") as c:
        c.headers["X-Daybook-Token"] = TOKEN
        yield c


@pytest.fixture
def wav_file(tmp_path) -> Path:
    """Three seconds of quiet noise; the fake transcriber ignores the content."""
    path = tmp_path / "memo.wav"
    rng = np.random.default_rng(0)
    samples = (rng.standard_normal(16_000 * 3) * 2000).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16_000)
        w.writeframes(samples.tobytes())
    return path


def understanding(**overrides) -> Understanding:
    data = {
        "title": "Northwind checklist sent; dentist call pending",
        "summary": "Sent Priya the Northwind export checklist. Still need to call the dentist.",
        "key_points": ["Checklist sent to Priya"],
        "mood": {"valence": 1, "label": "pleased"},
        "todos": [{"text": "Call the dentist about Thursday", "due_date": "2026-12-17", "topic": "Dentist"}],
        "topics": [
            {"name": "Northwind", "kind": "project", "existing_topic_id": None, "parent": "Work",
             "description": "Client data migration", "excerpt": "export checklist"},
            {"name": "Dentist", "kind": "topic", "existing_topic_id": None, "parent": None,
             "description": "Dental appointments", "excerpt": "call the dentist"},
            {"name": "Priya", "kind": "person", "existing_topic_id": None, "parent": None,
             "description": "Coworker", "excerpt": "sent it to Priya"},
        ],
        "people": ["Priya"],
    }
    data.update(overrides)
    return Understanding.model_validate(data)


def upload(client, wav_file) -> str:
    with open(wav_file, "rb") as f:
        r = client.post("/api/entries/upload", files={"file": ("memo.wav", f, "audio/wav")})
    assert r.status_code == 200, r.text
    return r.json()["entry_id"]


def run_pending(state) -> None:
    """Process queued entries synchronously instead of on the worker thread."""
    q = state.pipeline._queue
    while not q.empty():
        entry_id = q.get()
        state.pipeline._queued.discard(entry_id)
        state.pipeline.process(entry_id)
