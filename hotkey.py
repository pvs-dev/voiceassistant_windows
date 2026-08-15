"""Global hotkey engine built on gestures rather than key combinations.

The whole app is driven by one key (Right Ctrl by default), because a bare
Right Ctrl means nothing to any application — unlike modifier+navigation
combos such as Shift+PageDown, which silently extend the text selection you
are about to read aloud.

    hold          → dictate
    double-tap    → read the selection aloud
    tap           → stop / cancel whatever is running
    Esc           → discard the recording in progress

Detection uses `GetAsyncKeyState` polling (no low-level hook, so nothing is
swallowed and no antivirus gets nervous). Recording only begins once the key
has been down for `HOLD_MS`, which is what makes a tap distinguishable from a
hold; humans start speaking ~300 ms after pressing, so the delay is invisible.
"""

import logging
import threading
import time
from typing import Callable, Iterable

import ctypes

logger = logging.getLogger(__name__)

# How long the key must be down before it counts as "hold" (and recording
# starts) rather than a tap.
HOLD_MS = 180
# Maximum gap between two taps for them to read as a double-tap.
DOUBLE_TAP_MS = 400
# Re-trigger guard for the optional separate read-aloud key.
REPEAT_GUARD_MS = 800

POLL_INTERVAL = 0.01

VK_ESCAPE = 0x1B

# name -> VK. Left/right variants are addressed explicitly (0xA0-0xA5) so a
# right-side-only trigger really is right-side-only.
KEY_VKS: dict[str, int] = {
    "Left Ctrl": 0xA2, "Right Ctrl": 0xA3,
    "Left Shift": 0xA0, "Right Shift": 0xA1,
    "Left Alt": 0xA4, "Right Alt": 0xA5,
    "Left Win": 0x5B, "Right Win": 0x5C, "Menu": 0x5D,
    "Esc": 0x1B, "Tab": 0x09, "Backspace": 0x08, "Enter": 0x0D, "Space": 0x20,
    "Caps Lock": 0x14, "Num Lock": 0x90, "Scroll Lock": 0x91, "Pause": 0x13,
    "Insert": 0x2D, "Delete": 0x2E, "Home": 0x24, "End": 0x23,
    "Page Up": 0x21, "Page Down": 0x22,
    "Left": 0x25, "Up": 0x26, "Right": 0x27, "Down": 0x28,
}
KEY_VKS.update({f"F{i}": 0x6F + i for i in range(1, 25)})          # F1..F24
KEY_VKS.update({chr(c): c for c in range(0x41, 0x5B)})             # A..Z
KEY_VKS.update({chr(c): c for c in range(0x30, 0x3A)})             # 0..9
KEY_VKS.update({f"Num {i}": 0x60 + i for i in range(10)})          # Num 0..9

VK_NAMES = {vk: name for name, vk in KEY_VKS.items()}

DEFAULT_DICTATE_HOTKEY = ["Right Ctrl"]

# Keys that, if held together with the trigger, mean the user is typing a real
# shortcut (Right Ctrl+C) rather than gesturing at us. Seeing any of these
# cancels tap/double-tap detection for that press.
_POLLUTION_VKS = (
    tuple(range(0x41, 0x5B))          # A-Z
    + tuple(range(0x30, 0x3A))        # 0-9
    + (0x09, 0x0D, 0x20, 0x2E, 0x08)  # Tab, Enter, Space, Del, Backspace
    + (0x25, 0x26, 0x27, 0x28)        # arrows
    + (0x21, 0x22, 0x23, 0x24)        # PgUp/PgDn/End/Home
)


def _pressed(vk: int) -> bool:
    return (ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000) != 0


def describe(names: Iterable[str]) -> str:
    return " + ".join(names) or "—"


def vks_for(names: Iterable[str] | None, fallback: list[str]) -> list[int]:
    vks = [KEY_VKS[n] for n in (names or []) if n in KEY_VKS]
    return vks or [KEY_VKS[n] for n in fallback]


class HotkeyListener:
    """Polls the trigger key and emits semantic gesture events.

    Events are emitted from the polling thread; the app is expected to marshal
    them onto its own loop.

    on_dictate_start / on_dictate_stop — the key was held / released after a hold
    on_tap        — a short tap, fired immediately so "stop" feels instant
    on_read       — double-tap (or the separate read key, if configured)
    on_cancel     — Esc, only while `arm_cancel(True)` is in effect
    """

    def __init__(
        self,
        config,
        on_dictate_start: Callable,
        on_dictate_stop: Callable,
        on_tap: Callable,
        on_read: Callable,
        on_cancel: Callable,
    ):
        self._config = config
        self._on_dictate_start = on_dictate_start
        self._on_dictate_stop = on_dictate_stop
        self._on_tap = on_tap
        self._on_read = on_read
        self._on_cancel = on_cancel

        self._running = False
        self._thread: threading.Thread | None = None
        self._paused = False
        self._cancel_armed = False

        # trigger-key gesture state
        self._down = False
        self._down_at = 0.0
        self._hold_fired = False
        self._polluted = False
        self._last_tap_at = 0.0

        # separate read key state
        self._read_down = False
        self._last_read_at = 0.0

        # Esc state
        self._esc_down = False

        # capture mode (settings hotkey recorder)
        self._capture_cb: Callable | None = None
        self._capture_seen: set[int] = set()

    # ------------------------------------------------------------------ #
    # Lifecycle
    # ------------------------------------------------------------------ #

    def start(self) -> None:
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        logger.info("Hotkey listener started (%s)", describe(self._dictate_names()))

    def stop(self) -> None:
        self._running = False
        if self._thread:
            self._thread.join(timeout=1.0)

    def set_paused(self, paused: bool) -> None:
        self._paused = paused
        self._reset_gesture_state()
        logger.info("Hotkeys %s", "paused" if paused else "resumed")

    def is_paused(self) -> bool:
        return self._paused

    def arm_cancel(self, armed: bool) -> None:
        """Esc is a normal key everywhere; only listen for it while a recording
        is actually in progress."""
        self._cancel_armed = armed
        if armed:
            self._esc_down = _pressed(VK_ESCAPE)

    # ------------------------------------------------------------------ #
    # Capture mode — used by the hotkey recorder in Settings
    # ------------------------------------------------------------------ #

    def start_capture(self, callback: Callable[[list[str]], None]) -> None:
        """Collect the next key chord the user presses and hand back its names."""
        self._capture_seen = set()
        self._capture_cb = callback
        self._reset_gesture_state()

    def cancel_capture(self) -> None:
        self._capture_cb = None
        self._capture_seen = set()

    # ------------------------------------------------------------------ #
    # Config lookups (read live, so changes apply without a restart)
    # ------------------------------------------------------------------ #

    def _dictate_names(self) -> list[str]:
        names = self._config.get("hotkey_dictate") if self._config else None
        return list(names or DEFAULT_DICTATE_HOTKEY)

    def _dictate_vks(self) -> list[int]:
        return vks_for(self._dictate_names(), DEFAULT_DICTATE_HOTKEY)

    def _read_vks(self) -> list[int] | None:
        if not self._config or self._config.get("read_trigger") != "custom":
            return None
        return vks_for(self._config.get("hotkey_read"), DEFAULT_DICTATE_HOTKEY)

    def _reset_gesture_state(self) -> None:
        self._down = False
        self._hold_fired = False
        self._polluted = False
        self._last_tap_at = 0.0
        self._read_down = False

    # ------------------------------------------------------------------ #
    # Poll loop
    # ------------------------------------------------------------------ #

    def _loop(self) -> None:
        while self._running:
            try:
                if self._capture_cb is not None:
                    self._poll_capture()
                elif not self._paused:
                    self._poll_trigger()
                    self._poll_read_key()
                    self._poll_cancel()
            except Exception:
                logger.exception("Hotkey poll failed")
            time.sleep(POLL_INTERVAL)

    def _poll_capture(self) -> None:
        down = {vk for vk in KEY_VKS.values() if _pressed(vk)}
        if down:
            self._capture_seen |= down
        elif self._capture_seen:
            names = [VK_NAMES[vk] for vk in self._capture_seen if vk in VK_NAMES]
            # modifiers first so "Right Ctrl + F" doesn't come out as "F + Right Ctrl"
            names.sort(key=lambda n: (0 if KEY_VKS[n] in range(0xA0, 0xA6) else 1, n))
            cb, self._capture_cb = self._capture_cb, None
            self._capture_seen = set()
            if cb:
                cb(names[:3])

    def _poll_trigger(self) -> None:
        vks = self._dictate_vks()
        now = time.monotonic()
        is_down = bool(vks) and all(_pressed(vk) for vk in vks)

        if is_down and not self._down:
            self._down = True
            self._down_at = now
            self._hold_fired = False
            self._polluted = False
            return

        if is_down:
            # Only scan for competing keys while the trigger is actually held,
            # so idle CPU cost stays at one syscall per poll.
            if not self._polluted and any(
                _pressed(vk) for vk in _POLLUTION_VKS if vk not in vks
            ):
                self._polluted = True
            if not self._hold_fired and (now - self._down_at) * 1000 >= HOLD_MS:
                self._hold_fired = True
                self._on_dictate_start()
            return

        if not self._down:
            return

        # Released.
        self._down = False
        if self._hold_fired:
            self._hold_fired = False
            self._on_dictate_stop()
            self._last_tap_at = 0.0
            return

        if self._polluted:
            # Right Ctrl + C and friends — not a gesture aimed at us.
            self._polluted = False
            self._last_tap_at = 0.0
            return

        # A short tap. Fire it right away so "stop" has no perceptible lag,
        # then see whether it completes a double-tap.
        self._on_tap()
        if self._last_tap_at and (now - self._last_tap_at) * 1000 <= DOUBLE_TAP_MS:
            self._last_tap_at = 0.0
            self._on_read()
        else:
            self._last_tap_at = now

    def _poll_read_key(self) -> None:
        vks = self._read_vks()
        if not vks:
            return
        is_down = all(_pressed(vk) for vk in vks)
        if is_down and not self._read_down:
            self._read_down = True
            now = time.monotonic()
            if (now - self._last_read_at) * 1000 > REPEAT_GUARD_MS:
                self._last_read_at = now
                self._on_read()
        elif not is_down:
            self._read_down = False

    def _poll_cancel(self) -> None:
        if not self._cancel_armed:
            return
        is_down = _pressed(VK_ESCAPE)
        if is_down and not self._esc_down:
            self._esc_down = True
            self._on_cancel()
        elif not is_down:
            self._esc_down = False
