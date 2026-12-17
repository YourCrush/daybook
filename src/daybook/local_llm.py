"""The local alternative to Claude: an open-source model run by llama.cpp.

``LocalLLM`` has the same two methods as ``llm.LLM`` (``structured`` and
``stream_turn``), so the rest of Daybook doesn't care which one it's using.
``Assistant`` picks between them from the settings, and never falls back from
one to the other: with the local option chosen, journal text can't reach Claude.

The model runs in a child process (llama-server) that listens on 127.0.0.1 only,
on a free port, behind a random key. It starts on first use, stops when idle,
and takes turns on the GPU with the speech model.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from typing import TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from .llm import LLM, LLMError, NoApiKey
from .local_store import LOCAL_MODELS, LocalStore

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

START_TIMEOUT_S = 300
READ_TIMEOUT_S = 900  # a long entry on a slow CPU can take minutes to read
GPU_MARGIN_MIB = 2048  # left free for the search model, which runs alongside
CHARS_PER_TOKEN = 3.2  # on the safe side for English
CHAT_ANSWER_TOKENS = 3000


class NoLocalModel(NoApiKey):
    """The local option is chosen but its model isn't downloaded. Entries wait,
    exactly as they do for a missing API key."""


# ---- the server process ------------------------------------------------------------


class LocalServer:
    def __init__(self, store: LocalStore, log_dir: Path):
        self.store = store
        self.log_file = log_dir / "local-ai.log"
        self.model: str | None = None
        self.url = ""
        self.key = ""
        self.loading = False
        self.last_used = 0.0
        self._proc: subprocess.Popen | None = None
        self._job = None

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def command(self, exe: Path, model: str, port: int, idle_s: int) -> list[str]:
        cmd = [
            str(exe),
            "--model", str(self.store.model_path(model)),
            "--host", "127.0.0.1", "--port", str(port),
            "--ctx-size", str(LOCAL_MODELS[model].context),
            "--parallel", "1",
            "--fit-target", str(GPU_MARGIN_MIB),
            "--cache-ram", "0",
            "--offline", "--no-ui", "--no-slots",
            # Errors only, so journal text never ends up in the log.
            "--log-verbosity", "1",
            # If Daybook is killed and can't stop it, it still frees the memory.
            "--sleep-idle-seconds", str(idle_s + 120),
        ]
        if os.environ.get("DAYBOOK_DEVICE", "").strip().lower() == "cpu":
            cmd += ["--n-gpu-layers", "0"]
        return cmd

    def ensure(self, model: str, idle_s: int, before_start: Callable[[], None]) -> None:
        """Have the server running with this model. The caller holds the GPU lock."""
        if self.running and self.model == model:
            return
        self.stop()
        exe = self.store.server_path()
        if exe is None or not self.store.installed(model):
            raise NoLocalModel("Download the local model in Settings to finish processing entries.")
        before_start()
        self.loading = True
        try:
            self._start(exe, model, idle_s)
        except BaseException:
            self.stop()
            raise
        finally:
            self.loading = False

    def _start(self, exe: Path, model: str, idle_s: int) -> None:
        port, self.key = _free_port(), secrets.token_urlsafe(24)
        # Settings for llama.cpp (or Hugging Face) that happen to be in the
        # environment must not change what Daybook's copy does.
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("LLAMA_", "HF_", "HUGGING"))}
        env["LLAMA_API_KEY"] = self.key  # not on the command line, where other programs can read it
        t0 = time.monotonic()
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log_file, "wb") as out:
            self._proc = subprocess.Popen(
                self.command(exe, model, port, idle_s), cwd=exe.parent, env=env,
                stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        self._job = _stop_with_parent(self._proc)
        self.url, self.model = f"http://127.0.0.1:{port}", model
        while time.monotonic() - t0 < START_TIMEOUT_S:
            if self._proc.poll() is not None:
                log.error("llama-server stopped with code %s; see %s", self._proc.returncode, self.log_file)
                raise LLMError(
                    "The local model couldn't start. It may need more memory than this computer has free: close"
                    " other apps, or pick a smaller model in Settings."
                )
            try:
                if httpx.get(f"{self.url}/health", timeout=2, trust_env=False).status_code == 200:
                    log.info("Loaded %s in %.1fs", model, time.monotonic() - t0)
                    self.last_used = time.monotonic()
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.2)
        raise LLMError("The local model took too long to start. Try a smaller model in Settings.")

    def stop(self) -> None:
        proc, self._proc, self.model = self._proc, None, None
        if proc is None:
            return
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
            log.info("Stopped the local model")
        if self._job:
            _close_handle(self._job)
            self._job = None


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _stop_with_parent(proc: subprocess.Popen):
    """Windows: tie the server to Daybook, so it ends even if Daybook crashes."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class Basic(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class Extended(ctypes.Structure):
            _fields_ = [
                ("Basic", Basic), ("IoInfo", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        job = k32.CreateJobObjectW(None, None)
        info = Extended()
        info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if (
            not job
            or not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
            or not k32.AssignProcessToJobObject(job, int(proc._handle))
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        return job
    except Exception:
        log.warning("Couldn't tie the local model to Daybook's lifetime", exc_info=True)
        return None


def _close_handle(handle) -> None:
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32")
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle(handle)


# ---- requests ----------------------------------------------------------------------


class LocalLLM:
    """Answers the same calls as ``llm.LLM``, using the local model."""

    def __init__(self, settings, store: LocalStore, log_dir: Path):
        self.settings = settings
        self.store = store
        self.server = LocalServer(store, log_dir)
        # One big model on the GPU at a time. The pipeline shares this lock and
        # says how to unload its own models.
        self.gpu_lock = threading.Lock()
        self.free_gpu: Callable[[], None] = lambda: None
        self._watching = False

    def attach(self, gpu_lock: threading.Lock, free_gpu: Callable[[], None]) -> None:
        self.gpu_lock, self.free_gpu = gpu_lock, free_gpu

    @property
    def model(self) -> str:
        return self.settings.get().local_model

    def ready(self) -> bool:
        return self.store.ready(self.model)

    def status(self) -> dict:
        return {"model": self.model, "ready": self.ready(), "loaded": self.server.running and not self.server.loading,
                "loading": self.server.loading}

    def release(self) -> None:
        """Stop the server to free the GPU. The caller holds the GPU lock."""
        self.server.stop()

    def close(self) -> None:
        """Daybook is quitting: stop now, even mid-answer."""
        self.server.stop()

    @contextmanager
    def _serving(self):
        with self.gpu_lock:
            idle_s = self.settings.get().unload_after_minutes * 60
            self.server.ensure(self.model, idle_s, self.free_gpu)
            self._watch()
            try:
                yield
            finally:
                self.server.last_used = time.monotonic()

    def _watch(self) -> None:
        if self._watching:
            return
        self._watching = True

        def loop() -> None:
            while True:
                time.sleep(15)
                if not self.server.running or not self.gpu_lock.acquire(blocking=False):
                    continue
                try:
                    if time.monotonic() - self.server.last_used > self.settings.get().unload_after_minutes * 60:
                        self.server.stop()
                finally:
                    self.gpu_lock.release()

        threading.Thread(target=loop, name="local-ai-unload", daemon=True).start()

    def _complete(self, body: dict, on_text: Callable[[str], None] | None = None) -> dict:
        """One streamed completion. Returns text, tool_calls and finish_reason."""
        body = {"stream": True, "chat_template_kwargs": {"enable_thinking": False}, **body}
        text: list[str] = []
        calls: dict[int, dict] = {}
        finish = None
        try:
            with self._serving(), httpx.stream(
                "POST", f"{self.server.url}/v1/chat/completions", json=body,
                headers={"Authorization": f"Bearer {self.server.key}"},
                timeout=httpx.Timeout(30, read=READ_TIMEOUT_S),
                trust_env=False,  # never through a proxy: this is this computer
            ) as r:
                if r.status_code != 200:
                    r.read()
                    raise _error_from(r)
                for line in r.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    chunk = json.loads(data)
                    if "error" in chunk:
                        raise _error_message(chunk["error"])
                    for choice in chunk.get("choices") or []:
                        delta = choice.get("delta") or {}
                        if delta.get("content"):
                            text.append(delta["content"])
                            if on_text:
                                on_text(delta["content"])
                        for c in delta.get("tool_calls") or []:
                            call = calls.setdefault(c.get("index", 0), {"name": "", "arguments": ""})
                            fn = c.get("function") or {}
                            call["name"] += fn.get("name") or ""
                            call["arguments"] += fn.get("arguments") or ""
                        finish = choice.get("finish_reason") or finish
        except httpx.TimeoutException as e:
            raise LLMError("The local model took too long. Try again, or pick a smaller model in Settings.") from e
        except httpx.HTTPError as e:
            raise LLMError("The local model stopped unexpectedly. Try again.") from e
        return {"text": "".join(text), "tool_calls": [calls[i] for i in sorted(calls)], "finish_reason": finish}

    def structured(
        self, *, task: str, model: str, system: list[dict], user: str, schema: type[T],
        effort: str = "medium", max_tokens: int = 16_000, entry_id: str | None = None,
    ) -> T:
        shape = strict_schema(schema)
        instructions = "\n\n".join(b["text"] for b in system)
        # Small models do better when they also see the shape they're held to.
        instructions += "\n\nAnswer with one JSON object that matches this JSON schema:\n" + json.dumps(shape)
        context = LOCAL_MODELS[self.model].context
        body = {
            "messages": [{"role": "system", "content": instructions}, {"role": "user", "content": user}],
            "response_format": {"type": "json_schema", "json_schema": {"name": task, "strict": True, "schema": shape}},
            "max_tokens": min(max_tokens, context // 4),
        }
        for temperature in (0.2, 0.7):
            out = self._complete(body | {"temperature": temperature})
            if out["finish_reason"] == "length":
                problem = "The local model's answer was cut off."
                continue
            try:
                return schema.model_validate_json(out["text"])
            except ValidationError:
                problem = "The local model's answer didn't match the expected format."
                log.warning("%s (task %s)", problem, task)
        raise LLMError(f"{problem} Retry, or pick a larger model in Settings.")

    def stream_turn(
        self, *, task: str, model: str, system: list[dict], tools: list[dict], messages: list[dict],
        on_text: Callable[[str], None] | None = None, effort: str = "medium", max_tokens: int = 16_000,
    ) -> dict:
        """One chat turn, in and out in the shape ``llm.LLM.stream_turn`` uses."""
        lines = NumberedLines()
        chat = to_openai(messages, lines)
        context = LOCAL_MODELS[self.model].context
        prompt = "\n\n".join(b["text"] for b in system) + "\n\n" + CITE_BY_NUMBER
        fixed = len(prompt) + len(json.dumps(tools))
        budget = int((context - CHAT_ANSWER_TOKENS) * CHARS_PER_TOKEN) - fixed
        chat = fit_history(chat, budget)
        show = MarkerFilter(on_text) if on_text else None
        out = self._complete(
            {
                "messages": [{"role": "system", "content": prompt}, *chat],
                "tools": [
                    {"type": "function", "function": {
                        "name": t["name"], "description": t["description"], "parameters": t["input_schema"]}}
                    for t in tools
                ],
                "temperature": 0.3,
                "max_tokens": min(max_tokens, CHAT_ANSWER_TOKENS),
            },
            on_text=show,
        )
        if show:
            show.flush()
        display = lines.cite(out["text"])
        plain = "".join(b["text"] for b in display)
        content: list[dict] = [{"type": "text", "text": plain}] if plain.strip() else []
        for call in out["tool_calls"]:
            content.append({
                "type": "tool_use", "id": f"local_{uuid.uuid4().hex[:20]}", "name": call["name"],
                "input": _arguments(call["arguments"]),
            })
        if not content:
            raise LLMError("The local model didn't give an answer. Try asking again.")
        stop = "tool_use" if out["tool_calls"] else "max_tokens" if out["finish_reason"] == "length" else "end_turn"
        return {
            "content": content, "stop_reason": stop, "model": self.model,
            "display_content": display,
            # The answer with its [n] markers, so a later turn shows the model its own style.
            "local_text": out["text"],
        }


def _arguments(text: str) -> dict:
    try:
        value = json.loads(text or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _error_from(response: httpx.Response) -> LLMError:
    try:
        return _error_message(response.json()["error"])
    except (ValueError, KeyError, TypeError):
        return LLMError(f"The local model returned an error ({response.status_code}).")


def _error_message(error) -> LLMError:
    error = error if isinstance(error, dict) else {"message": str(error)}
    message = str(error.get("message") or "")
    if "context" in f"{error.get('type', '')} {message}".lower():
        return LLMError("This is too long for the local model to read at once. Try a shorter entry or date range.")
    log.warning("The local model returned an error: %s", error.get("type"))
    return LLMError(f"The local model returned an error: {message[:200] or 'unknown'}")


def strict_schema(schema: type[BaseModel]) -> dict:
    """The JSON schema with every property required, so none is silently skipped."""

    def walk(node):
        if isinstance(node, dict):
            node.pop("title", None) if isinstance(node.get("title"), str) else None
            node.pop("default", None)
            if isinstance(node.get("properties"), dict):
                node["required"] = list(node["properties"])
                node["additionalProperties"] = False
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    shape = copy.deepcopy(schema.model_json_schema())
    walk(shape)
    return shape


# ---- chat: citations, history ----------------------------------------------------------

CITE_BY_NUMBER = """\
How to cite: the lines you get from the tools are numbered, like "[12] We moved the \
meeting to Friday." After each statement about the journal, put the numbers of the \
lines it comes from in square brackets: "You moved the meeting to Friday [12]." Use \
only numbers you were given. Don't write the numbers any other way, and don't list \
sources at the end."""

MARKER = re.compile(r"[ \t]*\[(\d{1,5}(?:\s*[,;]\s*\d{1,5})*)\]")


class NumberedLines:
    """Gives every quoted journal line a number the model can cite, and turns
    ``[12]`` in its answer back into a link to that line.

    Numbers follow the order lines first appear in the conversation, so they're
    the same each time the conversation is replayed."""

    def __init__(self):
        self._numbers: dict[tuple[str, int], int] = {}
        self._lines: dict[int, dict] = {}

    def add(self, source: str, index: int, title: str, text: str) -> int:
        _, entry_id, where = (source.split(":", 2) + ["", ""])[:3]
        # The same transcript line can turn up in several passages.
        key = (f"{entry_id}:{text}", 0) if not where.isdigit() else (entry_id, int(where) + index)
        if key not in self._numbers:
            n = len(self._numbers) + 1
            self._numbers[key] = n
            self._lines[n] = {
                "type": "search_result_location", "source": source, "title": title,
                "start_block_index": index, "end_block_index": index + 1, "cited_text": text,
            }
        return self._numbers[key]

    def cite(self, text: str) -> list[dict]:
        """Split an answer at its markers into text blocks with citations."""
        blocks: list[dict] = []
        pos = 0
        for m in MARKER.finditer(text):
            found = [self._lines[int(n)] for n in re.findall(r"\d+", m.group(1)) if int(n) in self._lines]
            before = text[pos : m.start()]
            pos = m.end()
            if before or not blocks:
                blocks.append({"type": "text", "text": before, "citations": []})
            blocks[-1]["citations"] += [c for c in found if c not in blocks[-1]["citations"]]
        if text[pos:]:
            blocks.append({"type": "text", "text": text[pos:], "citations": []})
        return blocks


class MarkerFilter:
    """Passes streamed text on without its [n] markers."""

    def __init__(self, send: Callable[[str], None]):
        self.send = send
        self._held = ""

    def __call__(self, text: str) -> None:
        self._held = MARKER.sub("", self._held + text)
        # Hold back the end if it could be the start of a marker.
        m = re.search(r"[ \t]*(\[[\d\s,;]*)?$", self._held)
        ready, self._held = self._held[: m.start()], self._held[m.start() :]
        if ready:
            self.send(ready)

    def flush(self) -> None:
        if self._held:
            self.send(self._held)
            self._held = ""


def to_openai(messages: list[dict], lines: NumberedLines) -> list[dict]:
    """The stored conversation (in Claude's format) in the format llama.cpp takes."""
    out: list[dict] = []
    for message in messages:
        content = message["content"]
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
        if message["role"] == "assistant":
            text = message.get("local_text")
            if text is None:
                text = "".join(b.get("text", "") for b in content if b.get("type") == "text")
            msg: dict = {"role": "assistant", "content": text}
            calls = [
                {"id": b["id"], "type": "function",
                 "function": {"name": b["name"], "arguments": json.dumps(b.get("input") or {}, ensure_ascii=False)}}
                for b in content if b.get("type") == "tool_use"
            ]
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
            continue
        for block in content:
            if block.get("type") == "tool_result":
                out.append({"role": "tool", "tool_call_id": block["tool_use_id"],
                            "content": _numbered(block.get("content") or [], lines)})
            elif block.get("type") == "text":
                out.append({"role": "user", "content": block["text"]})
    return out


def _numbered(blocks: list[dict] | str, lines: NumberedLines) -> str:
    if isinstance(blocks, str):
        return blocks
    parts = []
    for block in blocks:
        if block.get("type") == "search_result":
            rows = [f"## {block['title']}"]
            for i, piece in enumerate(block["content"]):
                n = lines.add(block["source"], i, block["title"], piece["text"])
                rows.append(f"[{n}] {piece['text']}")
            parts.append("\n".join(rows))
        else:
            parts.append(block.get("text", ""))
    return "\n\n".join(parts)


LEFT_OUT = "(Left out to save space. Look it up again if you need it.)"


def fit_history(chat: list[dict], budget: int) -> list[dict]:
    """Make the conversation fit the model: first drop old lookups, then the oldest
    turns, then shorten what's left. The newest question is always kept."""

    def size() -> int:
        return sum(len(m["content"]) + len(json.dumps(m.get("tool_calls") or "")) for m in chat)

    chat = [dict(m) for m in chat]
    questions = [i for i, m in enumerate(chat) if m["role"] == "user"]
    newest = questions[-1] if questions else 0
    last_call = max((i for i, m in enumerate(chat) if m.get("tool_calls")), default=0)
    for i, m in enumerate(chat):
        if size() <= budget:
            return chat
        if m["role"] == "tool" and i < last_call:
            m["content"] = LEFT_OUT
    if size() > budget:
        chat = chat[newest:]
    tools = [m for m in chat if m["role"] == "tool"]
    over = size() - budget
    if over > 0 and tools:
        room = max(0, sum(len(m["content"]) for m in tools) - over) // len(tools)
        for m in tools:
            if len(m["content"]) > room:
                m["content"] = m["content"][:room].rsplit("\n", 1)[0] + "\n(The rest was too long to include.)"
    return chat


# ---- choosing between them ---------------------------------------------------------------


class Assistant:
    """What the rest of Daybook calls. Sends each request to Claude or to the local
    model, whichever the user chose, with no fallback between the two."""

    def __init__(self, settings, claude: LLM, local: LocalLLM):
        self.settings = settings
        self.claude = claude
        self.local = local

    @property
    def is_local(self) -> bool:
        return self.settings.get().ai == "local"

    def model_name(self, claude_model: str) -> str:
        return self.local.model if self.is_local else claude_model

    def structured(self, **kwargs):
        return (self.local if self.is_local else self.claude).structured(**kwargs)

    def stream_turn(self, *, messages: list[dict], **kwargs) -> dict:
        if self.is_local:
            return self.local.stream_turn(messages=messages, **kwargs)
        if any("local_text" in m for m in messages):
            # Answers the local model gave earlier in this chat; the extra key is ours.
            messages = [{k: v for k, v in m.items() if k != "local_text"} for m in messages]
        return self.claude.stream_turn(messages=messages, **kwargs)

    def client(self):
        return self.claude.client()
