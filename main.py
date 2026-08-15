import enum
import faulthandler
import logging
import os
import queue
import sys
import threading
import time
import tkinter as tk

import ctypes
from ctypes import wintypes

import customtkinter as ctk
import pyperclip

import autostart  # noqa: F401 — imported so PyInstaller bundles it
import layout
from config import Config
from history import History
from hotkey import HotkeyListener
from hud import Hud
from i18n import set_language, t
from onboarding import Onboarding
from recorder import AudioRecorder
from settings_dialog import show_settings
from sounds import play_start, play_stop
from tray import TrayIcon
from transcriber import Transcriber, TranscriptionError
from tts import TTSEngine
from ui_history import show_fix, show_history
from vocabulary import Vocabulary

logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s %(levelname)-7s %(module)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

# After a tap stops playback, ignore the read gesture briefly: a double-tap
# aimed at "stop" would otherwise immediately start reading again.
_READ_SUPPRESS_S = 0.7

# How long to wait after Ctrl+V before handing the clipboard back to the user.
# Some apps read the clipboard lazily, so restoring immediately can race the paste.
_CLIPBOARD_RESTORE_S = 0.6

# Sentinel `language` value meaning "use the active window's keyboard layout".
LAYOUT_LANGUAGE = "layout"

# Named mutex, also declared as AppMutex in the installer so setup can detect a
# running copy and offer to close it before overwriting the files.
_SINGLE_INSTANCE_MUTEX = "VoiceAssistantSingleInstance"
_ERROR_ALREADY_EXISTS = 183

# Title of the hidden tkinter root. The installer looks this window up by name
# and posts WM_CLOSE to it, so the app can exit cleanly before being replaced.
# Must stay in sync with SHUTDOWN_WINDOW in installer\VoiceAssistant.iss.
SHUTDOWN_WINDOW_TITLE = "VoiceAssistantShutdownListener"


class AppState(enum.Enum):
    IDLE         = "idle"
    RECORDING    = "recording"
    TRANSCRIBING = "transcribing"
    SPEAKING     = "speaking"


class VoiceAssistantApp:
    def __init__(self):
        self._config = Config()
        set_language(self._config.get("ui_language"))
        ctk.set_appearance_mode(self._config.get("theme") or "system")

        self._vocab = Vocabulary()
        self._history = History(self._config)
        self._recorder = AudioRecorder(self._config)
        self._transcriber = Transcriber(self._config, self._vocab)
        self._tts_engine = TTSEngine(self._config)

        self._state = AppState.IDLE
        self._lock = threading.Lock()
        self._target_hwnd: int = 0   # window to paste into, captured at record start
        self._suppress_read_until = 0.0

        # tkinter hidden root — acts as main event loop + dispatch pump
        self._root = tk.Tk()
        self._root.withdraw()
        # Hidden, but still a real top-level window: the installer finds it by
        # this title and posts WM_CLOSE to shut the app down cleanly before an
        # upgrade. (`taskkill` without /F is no good here — it only messages
        # *visible* windows, so it reports success and does nothing.) The title
        # is never shown anywhere because the window stays withdrawn.
        self._root.title(SHUTDOWN_WINDOW_TITLE)
        self._root.protocol("WM_DELETE_WINDOW", self._shutdown)
        self._queue: queue.Queue = queue.Queue()

        self._hud = Hud(self._root, self._recorder.level, self._recorder.elapsed)

        self._tray = TrayIcon(
            config=self._config,
            on_settings=self._open_settings,
            on_history=self._open_history,
            on_fix_last=self._open_fix_last,
            on_toggle_pause=self._toggle_pause,
            on_quit=self._shutdown,
            dispatch=self._dispatch,
        )
        self._hotkey = HotkeyListener(
            config=self._config,
            on_dictate_start=lambda: self._dispatch(self._on_dictate_start),
            on_dictate_stop=lambda: self._dispatch(self._on_dictate_stop),
            on_tap=lambda: self._dispatch(self._on_tap),
            on_read=lambda: self._dispatch(self._on_read),
            on_cancel=lambda: self._dispatch(self._on_cancel),
        )

    # ------------------------------------------------------------------ #
    # Dispatch pump
    # ------------------------------------------------------------------ #

    def _dispatch(self, fn, *args) -> None:
        self._queue.put((fn, args))

    def _poll_queue(self) -> None:
        try:
            while True:
                fn, args = self._queue.get_nowait()
                try:
                    fn(*args)
                except Exception:
                    logger.exception("Dispatched callback failed")
        except queue.Empty:
            pass
        self._root.after(20, self._poll_queue)

    # ------------------------------------------------------------------ #
    # Lifecycle
    # ------------------------------------------------------------------ #

    def run(self) -> None:
        self._hotkey.start()
        self._root.after(20, self._poll_queue)
        self._tray.run()
        if not self._config.get("first_run_done"):
            self._root.after(300, self._open_onboarding)
        else:
            # Only worth doing once setup is over — during onboarding the user
            # may still be choosing a different engine entirely.
            threading.Thread(target=self._transcriber.preload, daemon=True).start()
        logger.info("Voice Assistant started")
        self._root.mainloop()

    def _shutdown(self) -> None:
        logger.info("Shutting down")
        self._hotkey.stop()
        self._recorder.cleanup()
        self._tts_engine.stop()
        self._hud.hide()
        self._tray.stop()
        self._root.quit()

    # ------------------------------------------------------------------ #
    # Windows opened from the tray
    # ------------------------------------------------------------------ #

    def _open_onboarding(self) -> None:
        Onboarding(self._config, self._dispatch, on_done=self._on_settings_saved)

    def _open_settings(self) -> None:
        show_settings(self._config, self._vocab, self._hotkey, self._dispatch,
                      on_saved=self._on_settings_saved)

    def _on_settings_saved(self) -> None:
        set_language(self._config.get("ui_language"))
        ctk.set_appearance_mode(self._config.get("theme") or "system")
        self._tray.refresh()
        # The user may have just switched to offline or picked another model.
        threading.Thread(target=self._transcriber.preload, daemon=True).start()

    def _open_history(self) -> None:
        show_history(self._history, self._vocab,
                     on_paste=self._paste_text, on_copy=self._set_clipboard)

    def _open_fix_last(self) -> None:
        latest = self._history.latest()
        if not latest:
            self._tray.notify(t("tray.fix_last"), t("notify.nothing_yet"))
            return
        show_fix(self._vocab, latest, on_saved=lambda text: self._history.replace(0, text))

    def _toggle_pause(self) -> None:
        paused = not self._hotkey.is_paused()
        self._hotkey.set_paused(paused)
        if paused:
            self._cancel_recording(notify=False)
            self._tts_engine.stop()
        self._tray.set_paused(paused)

    # ------------------------------------------------------------------ #
    # Gesture handlers
    # ------------------------------------------------------------------ #

    def _on_dictate_start(self) -> None:
        """The trigger key has been held past the hold threshold."""
        with self._lock:
            if self._state == AppState.SPEAKING:
                stop_speech = True
            elif self._state == AppState.IDLE:
                self._state = AppState.RECORDING
                stop_speech = False
            else:
                return

        if stop_speech:
            self._stop_speaking()
            return

        # Remember which window has focus so we can paste back into it, and
        # settle the language while that window is still frontmost — the
        # keyboard layout is a per-window property, so asking later is too late.
        self._target_hwnd = ctypes.windll.user32.GetForegroundWindow()
        self._transcriber.set_language_override(self._resolve_language())

        try:
            self._recorder.start()
        except RuntimeError as e:
            self._tray.notify(t("notify.mic.title"), str(e))
            with self._lock:
                self._state = AppState.IDLE
            return

        if self._config.get("play_sounds"):
            play_start()
        self._hotkey.arm_cancel(True)
        self._tray.set_recording()
        if self._config.get("show_hud"):
            self._hud.show_recording()

    def _resolve_language(self) -> str | None:
        """Speech language for the take about to start. None = auto-detect."""
        configured = self._config.get("language")
        if configured != LAYOUT_LANGUAGE:
            return configured or None
        detected = layout.active_language()
        logger.debug("Layout language: %s", detected or "unknown -> auto")
        return detected

    def _on_dictate_stop(self) -> None:
        """Trigger key released after a hold. In toggle mode the release means
        nothing — recording continues until the next tap."""
        if self._config.get("dictation_mode") == "toggle":
            return
        self._finish_recording()

    def _on_tap(self) -> None:
        """A short tap: the universal stop. Fired immediately so it feels
        instant, before we know whether a double-tap is coming."""
        with self._lock:
            state = self._state
        if state == AppState.RECORDING:
            if self._config.get("dictation_mode") == "toggle":
                self._finish_recording()
            return
        if state == AppState.SPEAKING:
            self._suppress_read_until = time.monotonic() + _READ_SUPPRESS_S
            self._stop_speaking()

    def _on_read(self) -> None:
        if time.monotonic() < self._suppress_read_until:
            return
        with self._lock:
            if self._state != AppState.IDLE:
                return
            self._state = AppState.SPEAKING
        threading.Thread(target=self._copy_selection_worker, daemon=True).start()

    def _on_cancel(self) -> None:
        self._cancel_recording(notify=True)

    def _cancel_recording(self, notify: bool) -> None:
        with self._lock:
            if self._state != AppState.RECORDING:
                return
            self._state = AppState.IDLE
        self._recorder.discard()
        self._hotkey.arm_cancel(False)
        self._hud.hide()
        self._tray.set_idle()
        if notify:
            self._tray.notify(t("app.name"), t("notify.cancelled"))
        logger.info("Recording cancelled by the user")

    # ------------------------------------------------------------------ #
    # Dictation
    # ------------------------------------------------------------------ #

    def _finish_recording(self) -> None:
        with self._lock:
            if self._state != AppState.RECORDING:
                return
            self._state = AppState.TRANSCRIBING

        self._hotkey.arm_cancel(False)
        if self._config.get("play_sounds"):
            play_stop()

        wav_path = self._recorder.stop()
        if wav_path is None:
            logger.info("Recording too short, discarding")
            with self._lock:
                self._state = AppState.IDLE
            self._hud.hide()
            self._tray.set_idle()
            return

        self._tray.set_processing()
        if self._config.get("show_hud"):
            self._hud.show_transcribing()

        provider = self._config.get("provider")
        if provider != "local":
            key = self._config.get("gemini_api_key" if provider == "gemini" else "groq_api_key")
            if not key:
                self._on_transcription_error(t("notify.no_key.body"),
                                             title=t("notify.no_key.title"))
                return

        threading.Thread(target=self._transcription_worker, args=(wav_path,),
                         daemon=True).start()

    def _transcription_worker(self, wav_path: str) -> None:
        try:
            text = self._transcriber.transcribe(wav_path)
            self._dispatch(self._on_transcription_done, text)
        except TranscriptionError as e:
            self._dispatch(self._on_transcription_error, str(e))

    def _on_transcription_done(self, text: str) -> None:
        logger.info("Transcribed: %r", text)
        self._history.add(text)
        with self._lock:
            self._state = AppState.IDLE
        self._hud.hide()
        self._tray.set_idle()
        if text.strip():
            self._paste_text(text)

    def _on_transcription_error(self, msg: str, title: str | None = None) -> None:
        logger.error("Transcription error: %s", msg)
        with self._lock:
            self._state = AppState.IDLE
        self._hud.hide()
        self._tray.set_idle()
        self._tray.notify(title or t("notify.error.title"), msg)

    # ------------------------------------------------------------------ #
    # Read aloud
    # ------------------------------------------------------------------ #

    def _copy_selection_worker(self) -> None:
        # Give the user a moment to release the trigger, then copy the
        # selection. The clipboard is deliberately not cleared first, so a
        # failed auto-copy falls back to whatever the user copied by hand.
        previous = self._get_clipboard()
        try:
            time.sleep(0.15)
            _send_copy_keys()
        except Exception as e:
            logger.warning("Auto-copy failed: %s", e)
        time.sleep(0.5)  # some apps update the clipboard lazily
        self._dispatch(self._read_clipboard, previous)

    def _read_clipboard(self, previous: str = "") -> None:
        with self._lock:
            if self._state != AppState.SPEAKING:
                return

        text = self._get_clipboard()
        # Reading aloud has no business keeping the selection on the clipboard;
        # give back whatever was there before the simulated Ctrl+C.
        if previous and previous != text:
            self._restore_clipboard(text, previous)

        if not text.strip():
            self._abort_speaking(t("notify.tts.title"), t("notify.tts.empty"))
            return

        ok, err = self._tts_engine.is_available()
        if not ok:
            self._abort_speaking(t("notify.tts.error"), err)
            return

        logger.info("TTS: speaking %d chars", len(text))
        self._tray.set_speaking()
        if self._config.get("show_hud"):
            self._hud.show_speaking()
        self._tts_engine.speak(text, on_done=lambda: self._dispatch(self._on_speaking_done))

    def _abort_speaking(self, title: str, message: str) -> None:
        with self._lock:
            self._state = AppState.IDLE
        self._hud.hide()
        self._tray.set_idle()
        self._tray.notify(title, message)

    def _stop_speaking(self) -> None:
        with self._lock:
            self._state = AppState.IDLE
        self._tts_engine.stop()
        self._hud.hide()
        self._tray.set_idle()

    def _on_speaking_done(self) -> None:
        with self._lock:
            if self._state != AppState.SPEAKING:
                return
            self._state = AppState.IDLE
        self._hud.hide()
        self._tray.set_idle()

    # ------------------------------------------------------------------ #
    # Text insertion
    # ------------------------------------------------------------------ #

    def _paste_text(self, text: str) -> None:
        if not self._config.get("autopaste"):
            self._set_clipboard(text)
            self._tray.notify(t("app.name"), t("notify.paste_failed.body"))
            return
        # Whatever the user had copied is theirs; we borrow the clipboard and
        # hand it back once the paste has landed.
        previous = self._get_clipboard()
        self._set_clipboard(text)
        delay_s = self._config.get("paste_delay_ms") / 1000
        threading.Timer(delay_s, lambda: self._simulate_paste(text, previous)).start()

    def _set_clipboard(self, text: str) -> None:
        try:
            pyperclip.copy(text)
            logger.debug("Clipboard set (%d chars)", len(text))
        except Exception as e:
            logger.warning("Clipboard error: %s", e)

    def _get_clipboard(self) -> str:
        try:
            return pyperclip.paste() or ""
        except Exception:
            return ""

    def _restore_clipboard(self, ours: str, previous: str) -> None:
        # Only hand the old contents back if the clipboard still holds what we
        # put there — otherwise the user has copied something since and undoing
        # that would be worse than leaking our text.
        if self._get_clipboard() == ours:
            self._set_clipboard(previous)

    def _simulate_paste(self, pasted: str, previous: str) -> None:
        try:
            if not _focus_window(self._target_hwnd):
                # Ctrl+V would land in whatever window IS focused — possibly a
                # chat, on top of a selection. Never paste blind.
                logger.warning("Could not refocus hwnd=%s; leaving text in the clipboard",
                               self._target_hwnd)
                self._tray.notify(t("notify.paste_failed.title"),
                                  t("notify.paste_failed.body"))
                return
            _send_ctrl_v()
            logger.debug("Paste simulated via SendInput (hwnd=%s)", self._target_hwnd)
        except Exception as e:
            logger.warning("Paste failed: %s", e)
            self._tray.notify(t("notify.paste_failed.title"),
                              t("notify.paste_failed.body"))
            return

        if previous:
            threading.Timer(_CLIPBOARD_RESTORE_S,
                            lambda: self._restore_clipboard(pasted, previous)).start()


# ── Win32 focus handling ─────────────────────────────────────────────── #

def _focus_window(hwnd: int) -> bool:
    """Bring `hwnd` to the foreground and confirm it actually got there.

    Windows refuses `SetForegroundWindow` from a process that does not already
    own the foreground — it just returns false and steals nothing. The usual
    workaround is to attach our input queue to the target's thread for the
    duration of the call, which makes the two threads count as one for the
    foreground rules. Either way the result is *verified* rather than assumed:
    pasting into whatever window happens to be focused is how dictated text
    ends up in the wrong chat.
    """
    if not hwnd:
        return True  # nothing was captured; paste wherever focus already is

    user32 = ctypes.windll.user32
    if user32.GetForegroundWindow() == hwnd:
        return True

    user32.SetForegroundWindow(hwnd)
    if _await_foreground(hwnd):
        return True

    try:
        target_tid = user32.GetWindowThreadProcessId(hwnd, None)
        our_tid = ctypes.windll.kernel32.GetCurrentThreadId()
        if target_tid and target_tid != our_tid:
            user32.AttachThreadInput(our_tid, target_tid, True)
            try:
                user32.SetForegroundWindow(hwnd)
                user32.BringWindowToTop(hwnd)
            finally:
                user32.AttachThreadInput(our_tid, target_tid, False)
    except Exception:
        logger.debug("AttachThreadInput fallback failed", exc_info=True)

    return _await_foreground(hwnd)


def _await_foreground(hwnd: int, timeout_s: float = 0.25) -> bool:
    """SetForegroundWindow is asynchronous; give the switch a moment to land."""
    user32 = ctypes.windll.user32
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if user32.GetForegroundWindow() == hwnd:
            return True
        time.sleep(0.02)
    return False


# ── Win32 SendInput for reliable Ctrl+V ──────────────────────────────── #

class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk",         wintypes.WORD),
        ("wScan",       wintypes.WORD),
        ("dwFlags",     wintypes.DWORD),
        ("time",        wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG)),
    ]

class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("ki",   _KEYBDINPUT),
        ("_pad", ctypes.c_byte * 32),  # pad to MOUSEINPUT size (32 bytes) so INPUT = 40 bytes on 64-bit
    ]

class _INPUT(ctypes.Structure):
    _anonymous_ = ("_input",)
    _fields_ = [("type", wintypes.DWORD), ("_input", _INPUT_UNION)]

_INPUT_KEYBOARD  = 1
_KEYEVENTF_KEYUP = 0x0002
_VK_CONTROL      = 0x11
_VK_MENU         = 0x12
_VK_SHIFT        = 0x10
_VK_C            = 0x43
_VK_V            = 0x56
_EXTRA           = ctypes.pointer(wintypes.ULONG(0))

# Specific VK codes for modifier release
_VK_RSHIFT = 0xA1
_VK_LSHIFT = 0xA0
_VK_RMENU  = 0xA5
_VK_LMENU  = 0xA4


def _make_key(vk: int, up: bool = False) -> _INPUT:
    return _INPUT(
        type=_INPUT_KEYBOARD,
        ki=_KEYBDINPUT(wVk=vk, wScan=0,
                       dwFlags=_KEYEVENTF_KEYUP if up else 0,
                       time=0, dwExtraInfo=_EXTRA),
    )


_PASTE_EVENTS = (_INPUT * 4)(
    _make_key(_VK_CONTROL),
    _make_key(_VK_V),
    _make_key(_VK_V,       up=True),
    _make_key(_VK_CONTROL, up=True),
)


def _send_ctrl_v() -> None:
    sent = ctypes.windll.user32.SendInput(4, _PASTE_EVENTS, ctypes.sizeof(_INPUT))
    if sent != 4:
        raise RuntimeError(f"SendInput (Ctrl+V): sent {sent}/4 events")


def _send_copy_keys() -> None:
    """Send Ctrl+C, first releasing any modifier the user might still be
    holding from a custom read-aloud combo, so the target app sees a clean
    Ctrl+C rather than, say, Ctrl+Shift+C."""
    events = [_make_key(vk, up=True) for vk in
              (_VK_RMENU, _VK_LMENU, _VK_RSHIFT, _VK_LSHIFT, _VK_MENU, _VK_SHIFT)]
    events += [
        _make_key(_VK_CONTROL),
        _make_key(_VK_C),
        _make_key(_VK_C, up=True),
        _make_key(_VK_CONTROL, up=True),
    ]
    arr = (_INPUT * len(events))(*events)
    sent = ctypes.windll.user32.SendInput(len(events), arr, ctypes.sizeof(_INPUT))
    if sent != len(events):
        raise RuntimeError(f"SendInput (Copy): sent {sent}/{len(events)} events")


def _enable_dpi_awareness() -> None:
    """Declare per-monitor DPI awareness before any window exists.

    Left alone, customtkinter flips the process to PER_MONITOR the first time
    one of *its* windows is created — which is whenever the user happens to open
    Settings. Awareness is a process-wide property that changes what window
    coordinates and sizes mean, so the HUD looked different depending on whether
    the user had opened Settings earlier in the session: blurry (Windows
    stretching an unaware window) before, crisp and differently sized after.
    Setting it once, first thing, makes every window agree.
    """
    try:
        # PER_MONITOR_AWARE_V2 — the modern context, best behaviour on mixed-DPI
        # setups (this machine runs two monitors at different scales).
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PER_MONITOR_AWARE
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()  # system-wide, pre-8.1
    except Exception:
        logger.debug("Could not declare DPI awareness", exc_info=True)


def _claim_single_instance() -> bool:
    """Take the app-wide mutex. A second copy would mean two tray icons and two
    hotkey listeners racing each other for the same key."""
    try:
        handle = ctypes.windll.kernel32.CreateMutexW(None, False, _SINGLE_INSTANCE_MUTEX)
        if not handle:
            return True  # can't tell — better to run than to refuse
        if ctypes.windll.kernel32.GetLastError() == _ERROR_ALREADY_EXISTS:
            return False
        # Deliberately leaked: the handle must outlive this function and is
        # released by the OS when the process exits.
        globals()["_mutex_handle"] = handle
        return True
    except Exception:
        return True


def _warn_already_running() -> None:
    try:
        import tkinter.messagebox as mb
        root = tk.Tk()
        root.withdraw()
        mb.showinfo(t("app.name"), t("notify.already_running"))
        root.destroy()
    except Exception:
        pass


def _diag_dir() -> str:
    d = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "voice-assistant")
    os.makedirs(d, exist_ok=True)
    return d


def _warn_if_synced_folder() -> None:
    """Running from a OneDrive/Dropbox-synced folder makes the sync client lock
    or virtualise the bundled model files, which hard-crashes read-aloud. Warn
    the user to move the folder to a plain local path."""
    if not getattr(sys, "frozen", False):
        return
    path = os.path.dirname(sys.executable).lower()
    markers = ("onedrive", "\\dropbox", "google drive", "\\yandexdisk", "\\яндексдиск")
    if not any(m in path for m in markers):
        return
    try:
        import tkinter.messagebox as mb
        root = tk.Tk()
        root.withdraw()
        mb.showwarning(
            "Voice Assistant",
            "Приложение запущено из синхронизируемой папки (например OneDrive).\n\n"
            "Из-за этого чтение вслух (озвучка) будет падать — облачный клиент "
            "блокирует файлы моделей.\n\n"
            "Закройте приложение, переместите всю папку в обычный локальный путь "
            "(например C:\\VoiceAssistant) и запустите оттуда.",
        )
        root.destroy()
    except Exception:
        pass


def main() -> None:
    _enable_dpi_awareness()  # must precede every window, tk or otherwise

    if not _claim_single_instance():
        logger.info("Another instance is already running — exiting")
        set_language(Config().get("ui_language"))
        _warn_already_running()
        return

    _warn_if_synced_folder()
    # Capture native crashes (onnxruntime/espeak/etc.) to a file — windowed
    # builds have no console, so a hard crash would otherwise be invisible.
    try:
        faulthandler.enable(open(os.path.join(_diag_dir(), "crash.log"), "a",
                                 encoding="utf-8", buffering=1))
    except Exception:
        pass

    app = VoiceAssistantApp()
    try:
        app.run()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
