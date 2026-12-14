"""The desktop side of Daybook: the window, the tray icon and the global hotkey.

- Tray (Windows): closing the window can keep Daybook running in the
  notification area, so the hotkey and scheduled jobs keep working. The tray
  menu opens the window, starts or stops a recording, or quits.
- Hotkey: starts and stops a recording from anywhere. Windows uses
  RegisterHotKey (no extra permissions). macOS uses pynput, which needs
  Accessibility permission for Daybook (or the terminal that started it).
- Restart: used to finish restoring a backup. The app closes and starts itself
  again once the old process has let go of the data folder.

Everything here is optional: if a piece fails to start, Daybook still runs and
Settings shows what isn't available.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
from collections.abc import Callable
from typing import Any

from .api import WEB_DIR, AppState, RecordingProblem, start_recording, stop_recording

log = logging.getLogger(__name__)

HOTKEY_LABELS = {
    "ctrl+alt+d": "Ctrl+Alt+D",
    "ctrl+alt+r": "Ctrl+Alt+R",
    "ctrl+shift+space": "Ctrl+Shift+Space",
}


def hotkey_label(combo: str) -> str:
    label = HOTKEY_LABELS.get(combo, combo)
    return label.replace("Alt", "Option") if sys.platform == "darwin" else label


# ---- hotkeys ---------------------------------------------------------------


class WindowsHotkey:
    """A system-wide hotkey via RegisterHotKey, on its own thread and message loop."""

    MODS = {"ctrl": 0x0002, "alt": 0x0001, "shift": 0x0004}
    KEYS = {"d": 0x44, "r": 0x52, "space": 0x20}
    MOD_NOREPEAT = 0x4000
    WM_HOTKEY = 0x0312
    WM_QUIT = 0x0012

    def __init__(self, combo: str, callback: Callable[[], None]):
        self.combo = combo
        self.callback = callback
        self.status = "starting"
        self._tid: int | None = None
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> str:
        self._thread = threading.Thread(target=self._run, name="hotkey", daemon=True)
        self._thread.start()
        self._ready.wait(3)
        return self.status

    def _run(self) -> None:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._tid = kernel32.GetCurrentThreadId()
        *mods, key = self.combo.split("+")
        flags = self.MOD_NOREPEAT
        for m in mods:
            flags |= self.MODS[m]
        if not user32.RegisterHotKey(None, 1, flags, self.KEYS[key]):
            self.status = "in_use"
            self._ready.set()
            return
        self.status = "ok"
        self._ready.set()
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == self.WM_HOTKEY:
                    threading.Thread(target=self.callback, name="hotkey-action", daemon=True).start()
        finally:
            user32.UnregisterHotKey(None, 1)

    def stop(self) -> None:
        if self._tid is not None and self.status == "ok":
            import ctypes

            ctypes.windll.user32.PostThreadMessageW(self._tid, self.WM_QUIT, 0, 0)
            if self._thread:
                self._thread.join(timeout=2)


class MacHotkey:
    """A system-wide hotkey via pynput. macOS asks for Accessibility permission."""

    def __init__(self, combo: str, callback: Callable[[], None]):
        self.combo = combo
        self.callback = callback
        self.status = "starting"
        self._listener: Any = None

    def start(self) -> str:
        try:
            from pynput import keyboard
        except ImportError:
            self.status = "unavailable"
            return self.status
        # Ctrl stays Ctrl: Cmd+Option+D is the system shortcut for hiding the Dock.
        keys = {"ctrl": "<ctrl>", "alt": "<alt>", "shift": "<shift>", "space": "<space>"}
        spec = "+".join(keys.get(part, part) for part in self.combo.split("+"))

        def fire() -> None:
            threading.Thread(target=self.callback, name="hotkey-action", daemon=True).start()

        self._listener = keyboard.GlobalHotKeys({spec: fire})
        self._listener.start()
        self._listener.wait()
        trusted = getattr(self._listener, "IS_TRUSTED", True)
        self.status = "ok" if trusted else "needs_permission"
        return self.status

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()


# ---- the desktop -----------------------------------------------------------


class Desktop:
    def __init__(self, state: AppState, stop_server: Callable[[], None], with_window: bool):
        self.state = state
        self._stop_server = stop_server
        self.with_window = with_window
        self.window: Any = None
        self.tray: Any = None
        self.hotkey: WindowsHotkey | MacHotkey | None = None
        self.restart_requested = False
        self._quitting = False
        self._told_about_tray = False
        self._icons: dict[bool, Any] = {}
        self._lock = threading.Lock()

    # -- what the API reads

    @property
    def has_window(self) -> bool:
        return self.window is not None

    @property
    def can_restart(self) -> bool:
        return True

    def status(self) -> dict:
        combo = self.state.settings.get().hotkey
        return {
            "platform": sys.platform,
            "has_window": self.has_window,
            "tray": self.tray is not None,
            "hotkey": "off" if combo == "off" else (self.hotkey.status if self.hotkey else "unavailable"),
            "hotkey_label": hotkey_label(combo) if combo != "off" else None,
            "hotkey_choices": [{"id": k, "label": hotkey_label(k)} for k in HOTKEY_LABELS],
            "can_restart": self.can_restart,
        }

    # -- starting and stopping

    def start(self) -> None:
        # Only with the app window: a browser session (often a developer's) shouldn't
        # grab a system-wide shortcut or put an icon in the tray.
        if not self.with_window:
            return
        if sys.platform == "win32":
            self._start_tray()
        self._start_hotkey()

    def stop(self) -> None:
        if self.hotkey:
            self.hotkey.stop()
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                log.debug("Tray stop failed", exc_info=True)

    def attach_window(self, window: Any) -> None:
        self.window = window
        window.events.closing += self._on_closing

    def settings_changed(self) -> None:
        if not self.with_window:
            return
        combo = self.state.settings.get().hotkey
        if self.hotkey is None or self.hotkey.combo != combo:
            if self.hotkey:
                self.hotkey.stop()
                self.hotkey = None
            self._start_hotkey()

    # -- window

    def _on_closing(self) -> bool:
        """Closing the window hides it to the tray, unless quitting."""
        if self._quitting or self.tray is None or not self.state.settings.get().keep_running_in_tray:
            return True
        self.window.hide()
        if not self._told_about_tray:
            self._told_about_tray = True
            self._notify("Daybook is still running here. Right-click the icon to quit.")
        return False

    def show(self) -> None:
        if self.window:
            self.window.show()
            self.window.restore()

    def choose_folder(self) -> str | None:
        import webview

        picked = self.window.create_file_dialog(webview.FileDialog.FOLDER)
        return str(picked[0]) if picked else None

    def quit(self) -> None:
        self._quitting = True
        if self.window:
            self.window.destroy()
        else:
            self._stop_server()

    def restart(self) -> None:
        self.restart_requested = True
        # Let the HTTP response go out first.
        threading.Timer(0.5, self.quit).start()

    # -- recording

    def toggle_recording(self) -> None:
        with self._lock:
            try:
                if self.state.recorder.is_recording:
                    stop_recording(self.state)
                    self._notify("Saved. Daybook is transcribing it now.")
                else:
                    start_recording(self.state)
                    combo = self.state.settings.get().hotkey
                    again = f"Press {hotkey_label(combo)} again" if combo != "off" else "Use the tray menu"
                    self._notify(f"Recording. {again} to stop and save.")
            except RecordingProblem as e:
                self._notify(str(e))

    def recording_changed(self, recording: bool) -> None:
        self._sound(recording)
        if self.tray:
            self.tray.icon = self._icon(recording)
            self.tray.title = "Daybook: recording" if recording else "Daybook"
            self.tray.update_menu()

    # -- pieces

    def _start_hotkey(self) -> None:
        combo = self.state.settings.get().hotkey
        if combo == "off":
            return
        cls = WindowsHotkey if sys.platform == "win32" else MacHotkey if sys.platform == "darwin" else None
        if cls is None:
            return
        try:
            self.hotkey = cls(combo, self.toggle_recording)
            status = self.hotkey.start()
            log.info("Hotkey %s: %s", combo, status)
        except Exception:
            log.exception("Couldn't set up the hotkey")
            self.hotkey = None

    def _icon(self, recording: bool):
        if recording not in self._icons:
            from PIL import Image, ImageDraw

            base = Image.open(WEB_DIR / "favicon.png").convert("RGBA").resize((64, 64))
            if recording:
                draw = ImageDraw.Draw(base)
                draw.ellipse((36, 36, 63, 63), fill=(214, 48, 49, 255), outline=(255, 255, 255, 255), width=3)
            self._icons[recording] = base
        return self._icons[recording]

    def _start_tray(self) -> None:
        try:
            import pystray
        except ImportError:
            return

        def recording_label(_item) -> str:
            return "Stop and save recording" if self.state.recorder.is_recording else "Start recording"

        menu = pystray.Menu(
            pystray.MenuItem("Open Daybook", lambda: self.show(), default=True),
            pystray.MenuItem(recording_label, lambda: threading.Thread(target=self.toggle_recording, daemon=True).start()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit Daybook", lambda: self.quit()),
        )
        try:
            self.tray = pystray.Icon("Daybook", self._icon(False), "Daybook", menu)
            threading.Thread(target=self.tray.run, name="tray", daemon=True).start()
        except Exception:
            log.exception("Couldn't show the tray icon")
            self.tray = None

    def _notify(self, message: str) -> None:
        log.info("Notice: %s", message)
        if self.tray:
            try:
                self.tray.notify(message, "Daybook")
            except Exception:
                log.debug("Tray notification failed", exc_info=True)

    @staticmethod
    def _sound(recording: bool) -> None:
        try:
            if sys.platform == "win32":
                import winsound

                winsound.MessageBeep(winsound.MB_OK if recording else winsound.MB_ICONASTERISK)
            elif sys.platform == "darwin":
                name = "Tink" if recording else "Pop"
                subprocess.Popen(["afplay", f"/System/Library/Sounds/{name}.aiff"])
        except Exception:
            log.debug("Couldn't play the recording sound", exc_info=True)
