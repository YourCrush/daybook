"""The files behind the "run everything on this computer" option: which models are
offered, and downloading, checking and removing them.

Nothing here is downloaded unless the user picks the local option. Everything
lives in ``<data folder>/local-ai``, so removing a model gives the space back.

Two things are needed: a language model (one GGUF file) and llama.cpp, the
program that runs it. Both are pinned to exact versions, and every file is
checked against a SHA-256 written here before it's used, so a changed or
tampered download is never run.
"""

from __future__ import annotations

import hashlib
import logging
import platform
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import httpx

log = logging.getLogger(__name__)

CHUNK = 1024 * 1024
SPARE_BYTES = 2 * 10**9  # leave at least this much disk free


class LocalAIError(RuntimeError):
    """Something to tell the user about the local model."""


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Download:
    url: str
    size: int
    sha256: str

    @property
    def filename(self) -> str:
        return self.url.rsplit("/", 1)[1]


@dataclass(frozen=True)
class LocalModel:
    key: str
    label: str
    file: Download
    context: int  # tokens the server is started with
    needs: str  # shown next to the choice
    about: str


def _hf(repo: str, revision: str, name: str, size: int, sha256: str) -> Download:
    return Download(f"https://huggingface.co/{repo}/resolve/{revision}/{name}", size, sha256)


# Gemma 4 by Google, Apache 2.0. These are Google's own 4-bit files, trained to
# be used at that size.
LOCAL_MODELS: dict[str, LocalModel] = {
    m.key: m
    for m in (
        LocalModel(
            "gemma-4-e4b", "Gemma 4 E4B (small)",
            _hf("google/gemma-4-E4B-it-qat-q4_0-gguf", "4b4a2c1d584be7264f87aac328a1bc739ce81b6c",
                "gemma-4-E4B_q4_0-it.gguf", 5_154_941_280,
                "676c35070db6dbe52f93e9c864ee0fba4eddea94b9c875d9cb10daff453fbaee"),
            32_768, "8 GB of GPU memory, or 16 GB of memory without a GPU",
            "Runs on most computers. Misses more details than the bigger ones.",
        ),
        LocalModel(
            "gemma-4-12b", "Gemma 4 12B (medium)",
            _hf("google/gemma-4-12B-it-qat-q4_0-gguf", "29d097773436b69ff9feafd636ab4cf873786537",
                "gemma-4-12b-it-qat-q4_0.gguf", 6_975_879_296,
                "93567e57a8fe10b23569b9d9ec38cd005deedf71e29477c421a4b83f418a538b"),
            32_768, "12 GB of GPU memory, or a Mac with 16 GB",
            "The best balance for a recent gaming PC or Mac.",
        ),
        LocalModel(
            "gemma-4-26b", "Gemma 4 26B (large)",
            _hf("google/gemma-4-26B-A4B-it-qat-q4_0-gguf", "d1c082be9cf3c8a514acf63b8761f4b41935842e",
                "gemma-4-26B_q4_0-it.gguf", 14_439_363_584,
                "3eca3b8f6d7baf218a7dd6bba5fb59a56ee25fe2d567b6f5f589b4f697eca51d"),
            32_768, "24 GB of GPU memory, or a Mac with 32 GB",
            "The most capable of the three.",
        ),
    )
}
DEFAULT_LOCAL_MODEL = "gemma-4-12b"

# llama.cpp v1.2.0 (MIT license), from the project's own GitHub releases. The
# Vulkan builds use NVIDIA, AMD and Intel GPUs alike, and the CPU without one.
RUNTIME_VERSION = "b13368"
_GH = f"https://github.com/ggml-org/llama.cpp/releases/download/{RUNTIME_VERSION}/llama-{RUNTIME_VERSION}-bin-"
RUNTIMES: dict[tuple[str, str], Download] = {
    ("win32", "x64"): Download(
        _GH + "win-vulkan-x64.zip", 30_696_248,
        "77549767d85ad0fa04d8c5823394baad7b24ee032e2f444b065c65d51e125a07"),
    ("win32", "arm64"): Download(
        _GH + "win-vulkan-arm64.zip", 18_888_251,
        "2ec662c8493b390b331fd7ac5162a7841f8c41555422f30767326817c0947400"),
    ("darwin", "arm64"): Download(
        _GH + "macos-arm64.tar.gz", 17_629_551,
        "615d610946ca893197d29d6fe4fced29db4a65aafc06c6883617902cdf8b066c"),
    ("linux", "x64"): Download(
        _GH + "ubuntu-vulkan-x64.tar.gz", 29_003_767,
        "cf3808175fe69d93f2b5283a9585638603cb61a7b4e6bb7e03fc2f8994ebddd5"),
    ("linux", "arm64"): Download(
        _GH + "ubuntu-vulkan-arm64.tar.gz", 24_392_530,
        "fc115b1915440b027e787cbeb323afca71c79f461ac3e264f0df744b0c4f31be"),
}


def runtime_download() -> Download | None:
    machine = platform.machine().lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "x64" if machine in ("amd64", "x86_64") else machine
    return RUNTIMES.get((sys.platform, arch))


# ---- this computer ---------------------------------------------------------------


def _ram_bytes() -> int | None:
    try:
        if sys.platform == "win32":
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong)
                    for n in ("total", "avail", "total_page", "avail_page", "total_virt", "avail_virt", "ext")
                ]

            m = MemoryStatus(length=ctypes.sizeof(MemoryStatus))
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.total or None
        import os

        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except Exception:
        log.debug("Couldn't read the amount of memory", exc_info=True)
        return None


@lru_cache(maxsize=1)
def hardware() -> dict:
    """Memory and NVIDIA GPU, to suggest a model. Cheap: doesn't import PyTorch."""
    gpu, vram = None, None
    exe = shutil.which("nvidia-smi")
    if exe:
        try:
            out = subprocess.run(
                [exe, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout.strip().splitlines()
            gpu, mib = (p.strip() for p in out[0].rsplit(",", 1))
            vram = round(int(mib) / 1024)
        except Exception:
            log.debug("Couldn't ask nvidia-smi about the GPU", exc_info=True)
    ram = _ram_bytes()
    return {"gpu": gpu, "gpu_memory_gb": vram, "memory_gb": round(ram / 2**30) if ram else None}


def suggested_model(hw: dict) -> str:
    if sys.platform == "darwin":
        shared = hw["memory_gb"] or 0
        return "gemma-4-26b" if shared >= 32 else "gemma-4-12b" if shared >= 16 else "gemma-4-e4b"
    vram = hw["gpu_memory_gb"] or 0
    return "gemma-4-26b" if vram >= 20 else "gemma-4-12b" if vram >= 11 else "gemma-4-e4b"


# ---- the store ---------------------------------------------------------------------


class LocalStore:
    """Downloads, checks, lists and removes the local model files."""

    def __init__(self, root: Path, on_ready: Callable[[], None] | None = None):
        self.root = root
        self.on_ready = on_ready
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._progress: dict | None = None
        self._error: dict | None = None

    # -- what's here

    def model_path(self, key: str) -> Path:
        return self.root / "models" / LOCAL_MODELS[key].file.filename

    def runtime_dir(self) -> Path:
        return self.root / "llama.cpp" / RUNTIME_VERSION

    def server_path(self) -> Path | None:
        name = "llama-server.exe" if sys.platform == "win32" else "llama-server"
        return next(iter(sorted(self.runtime_dir().rglob(name))), None) if self.runtime_dir().is_dir() else None

    def installed(self, key: str) -> bool:
        """The final name only ever exists for a file that passed its check."""
        f = self.model_path(key)
        return f.is_file() and f.stat().st_size == LOCAL_MODELS[key].file.size

    def ready(self, key: str) -> bool:
        return self.installed(key) and self.server_path() is not None

    @property
    def downloading(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def status(self) -> dict:
        hw = hardware()
        models = []
        for m in LOCAL_MODELS.values():
            part = _part(self.model_path(m.key))
            models.append({
                "key": m.key, "label": m.label, "bytes": m.file.size, "needs": m.needs, "about": m.about,
                "installed": self.ready(m.key),
                "partial_bytes": part.stat().st_size if part.exists() else 0,
            })
        return {
            "supported": runtime_download() is not None,
            "models": models,
            "suggested": suggested_model(hw),
            "hardware": hw,
            "free_bytes": shutil.disk_usage(_existing(self.root)).free,
            "download": dict(self._progress) if self._progress and self.downloading else None,
            "error": self._error,
        }

    # -- downloading

    def start_download(self, key: str) -> None:
        if key not in LOCAL_MODELS:
            raise LocalAIError("That isn't one of the models Daybook offers.")
        if runtime_download() is None:
            raise LocalAIError("The local option isn't available for this kind of computer.")
        with self._lock:
            if self.downloading:
                raise LocalAIError("A download is already running.")
            self._cancel.clear()
            self._error = None
            self._progress = {"model": key, "stage": "downloading", "done": 0, "total": LOCAL_MODELS[key].file.size}
            self._thread = threading.Thread(target=self._run, args=(key,), name="local-ai-download", daemon=True)
            self._thread.start()

    def _run(self, key: str) -> None:
        try:
            self.install(key)
        except Cancelled:
            log.info("Download of %s cancelled", key)
            return
        except LocalAIError as e:
            self._error = {"model": key, "message": str(e)}
            return
        except Exception as e:
            log.exception("Download of %s failed", key)
            self._error = {"model": key, "message": f"The download failed: {e}"}
            return
        if self.on_ready:
            try:
                self.on_ready()
            except Exception:
                log.exception("Couldn't resume waiting entries after the download")

    def install(self, key: str) -> None:
        """Download whatever is missing for a model. Blocks until it's ready to use."""
        model, runtime = LOCAL_MODELS[key], runtime_download()
        if runtime is None:
            raise LocalAIError("The local option isn't available for this kind of computer.")
        if not self.installed(key):
            part = _part(self.model_path(key))
            needed = model.file.size - (part.stat().st_size if part.exists() else 0)
            free = shutil.disk_usage(_existing(self.root)).free
            if free < needed + SPARE_BYTES:
                raise LocalAIError(
                    f"There isn't enough free disk space: this needs {(needed + SPARE_BYTES) / 1e9:.0f} GB,"
                    f" and {free / 1e9:.0f} GB is free."
                )
        if self.server_path() is None:
            archive = self.root / "llama.cpp" / runtime.filename
            self._fetch(runtime, archive, report=False)
            try:
                _unpack(archive, self.runtime_dir())
            finally:
                archive.unlink(missing_ok=True)
            if self.server_path() is None:
                raise LocalAIError("The program that runs the model is missing from its download.")
        if not self.installed(key):
            self._fetch(model.file, self.model_path(key), report=True)
        log.info("%s is ready", model.label)

    def _fetch(self, d: Download, dest: Path, report: bool) -> None:
        """Download to ``<dest>.part``, resuming if there is one, and check it."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = _part(dest)
        for attempt in range(4):
            try:
                self._stream(d, part, report)
                break
            except httpx.HTTPError as e:
                if attempt == 3:
                    raise LocalAIError(
                        "The download stopped. Check your internet connection, then press Download to pick up"
                        " where it left off."
                    ) from e
                log.warning("Download interrupted (%s); trying again", e)
                if self._cancel.wait(2 * (attempt + 1)):
                    raise Cancelled from e
        if report and self._progress:
            self._progress["stage"] = "checking"
        digest = hashlib.sha256()
        with open(part, "rb") as f:
            while block := f.read(8 * CHUNK):
                if self._cancel.is_set():
                    raise Cancelled
                digest.update(block)
        if digest.hexdigest() != d.sha256:
            part.unlink(missing_ok=True)
            raise LocalAIError("The downloaded file didn't match its checksum, so it was removed. Try again.")
        part.replace(dest)

    def _stream(self, d: Download, part: Path, report: bool) -> None:
        have = part.stat().st_size if part.exists() else 0
        if have > d.size:
            part.unlink()
            have = 0
        if have == d.size:
            return
        headers = {"Range": f"bytes={have}-"} if have else {}
        timeout = httpx.Timeout(30, read=60)
        with httpx.stream("GET", d.url, headers=headers, follow_redirects=True, timeout=timeout) as r:
            r.raise_for_status()
            if have and r.status_code != 206:
                have = 0  # the server sent the whole file instead of the rest
            with open(part, "ab" if have else "wb") as f:
                for block in r.iter_bytes(CHUNK):
                    if self._cancel.is_set():
                        raise Cancelled
                    f.write(block)
                    have += len(block)
                    if have > d.size:
                        raise LocalAIError("The download is bigger than expected, so it was stopped.")
                    if report and self._progress:
                        self._progress["done"] = have
        if have < d.size:
            raise httpx.ReadError("The connection closed early")

    def cancel(self) -> None:
        """Stop the download and delete the unfinished file."""
        self._cancel.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=90)
        self._error = None
        if not self.downloading:
            for part in self.root.rglob("*.part"):
                part.unlink(missing_ok=True)

    # -- removing

    def remove(self, key: str) -> int:
        """Delete a model (the caller stops it first). Returns the bytes freed."""
        if self.downloading:
            raise LocalAIError("Wait for the download to finish, or cancel it first.")
        freed = 0
        for f in (self.model_path(key), _part(self.model_path(key))):
            if f.exists():
                size = f.stat().st_size
                f.unlink()
                freed += size
        if not any(self.model_path(k).exists() or _part(self.model_path(k)).exists() for k in LOCAL_MODELS):
            # The last model is gone; nothing else uses llama.cpp.
            shutil.rmtree(self.root, ignore_errors=True)
        self._error = None
        log.info("Removed %s (%.1f GB)", key, freed / 1e9)
        return freed


def _part(dest: Path) -> Path:
    return dest.with_name(dest.name + ".part")


def _existing(path: Path) -> Path:
    while not path.exists():
        path = path.parent
    return path


def _unpack(archive: Path, dest: Path) -> None:
    """Unpack into a temporary folder first, so ``dest`` is only ever complete."""
    tmp = dest.with_name(f".unpacking-{time.time_ns()}")
    tmp.mkdir(parents=True)
    try:
        if archive.suffix == ".zip":
            with zipfile.ZipFile(archive) as z:
                root = tmp.resolve()
                for name in z.namelist():
                    if root not in (root / name).resolve().parents:
                        raise LocalAIError("The program's download has an unsafe path in it.")
                z.extractall(tmp)
        else:
            with tarfile.open(archive) as t:
                t.extractall(tmp, filter="data")
        if dest.exists():
            shutil.rmtree(dest)
        tmp.replace(dest)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
