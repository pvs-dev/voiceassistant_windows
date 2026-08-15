"""Gesture state machine, driven by a fake keyboard.

`hotkey._pressed` is the single point where the real `GetAsyncKeyState` is
consulted, so swapping it lets these run headless and deterministically.

The false-positive cases matter as much as the happy paths: the trigger is a
bare Right Ctrl, so anything the user presses *with* it (Right Ctrl+C) must not
read as a gesture.
"""

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import hotkey  # noqa: E402

VK_RCTRL = 0xA3
VK_C = 0x43

_down: set[int] = set()


@pytest.fixture(autouse=True)
def fake_keyboard(monkeypatch):
    _down.clear()
    monkeypatch.setattr(hotkey, "_pressed", lambda vk: vk in _down)
    yield
    _down.clear()


class _Config:
    def __init__(self, **overrides):
        self._data = {
            "hotkey_dictate": ["Right Ctrl"],
            "read_trigger": "double_tap",
            "hotkey_read": ["Right Ctrl"],
            **overrides,
        }

    def get(self, key):
        return self._data.get(key)


@pytest.fixture
def listener():
    events: list[str] = []
    hk = hotkey.HotkeyListener(
        _Config(),
        on_dictate_start=lambda: events.append("start"),
        on_dictate_stop=lambda: events.append("stop"),
        on_tap=lambda: events.append("tap"),
        on_read=lambda: events.append("read"),
        on_cancel=lambda: events.append("cancel"),
    )
    hk.events = events
    return hk


def press(hk, keys, ms):
    """Hold `keys` for `ms` of wall-clock time, polling as the real loop would."""
    _down.clear()
    _down.update(keys)
    for _ in range(max(1, ms // 10)):
        hk._poll_trigger()
        time.sleep(hotkey.POLL_INTERVAL)
    _down.clear()
    hk._poll_trigger()


def test_hold_starts_and_stops_dictation(listener):
    press(listener, [VK_RCTRL], 600)
    assert listener.events == ["start", "stop"]


def test_short_tap_does_not_record(listener):
    press(listener, [VK_RCTRL], 60)
    assert listener.events == ["tap"]


def test_double_tap_triggers_read(listener):
    press(listener, [VK_RCTRL], 60)
    press(listener, [VK_RCTRL], 60)
    assert listener.events == ["tap", "tap", "read"]


def test_taps_too_far_apart_do_not_read(listener):
    press(listener, [VK_RCTRL], 60)
    time.sleep((hotkey.DOUBLE_TAP_MS + 150) / 1000)
    press(listener, [VK_RCTRL], 60)
    assert "read" not in listener.events


def test_triple_tap_reads_once(listener):
    for _ in range(3):
        press(listener, [VK_RCTRL], 50)
    assert listener.events.count("read") == 1


def test_shortcut_with_trigger_is_not_a_gesture(listener):
    """Right Ctrl+C is the user talking to their app, not to us."""
    press(listener, [VK_RCTRL, VK_C], 80)
    assert listener.events == []


def test_repeated_shortcut_does_not_read_aloud(listener):
    press(listener, [VK_RCTRL, VK_C], 70)
    press(listener, [VK_RCTRL, VK_C], 70)
    assert listener.events == []


def test_escape_only_fires_while_armed(listener):
    _down.add(hotkey.VK_ESCAPE)
    listener._poll_cancel()
    assert listener.events == []

    listener.arm_cancel(True)
    _down.clear()
    listener._poll_cancel()
    _down.add(hotkey.VK_ESCAPE)
    listener._poll_cancel()
    assert listener.events == ["cancel"]


def test_pause_discards_an_in_flight_gesture(listener):
    """Pausing mid-hold must not leave half a gesture behind: releasing the key
    afterwards should not fire a stray 'stop' at a listener that is meant to be
    deaf."""
    _down.add(VK_RCTRL)
    for _ in range(30):
        listener._poll_trigger()
        time.sleep(hotkey.POLL_INTERVAL)
    assert listener.events == ["start"]

    listener.set_paused(True)
    _down.clear()
    listener._poll_trigger()

    assert listener.events == ["start"]
    assert listener.is_paused()
