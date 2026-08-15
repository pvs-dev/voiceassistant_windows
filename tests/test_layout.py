"""Keyboard-layout language detection and how it feeds the transcriber."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import layout  # noqa: E402


def test_maps_known_layouts():
    assert layout._PRIMARY_LANGS[0x19] == "ru"
    assert layout._PRIMARY_LANGS[0x09] == "en"
    assert layout._PRIMARY_LANGS[0x22] == "uk"


def test_active_language_returns_a_code_or_none():
    result = layout.active_language()
    assert result is None or (isinstance(result, str) and len(result) == 2)


def test_unmapped_layout_falls_back_to_auto(monkeypatch):
    """An exotic layout must degrade to auto-detect, never to a wrong guess."""
    class _FakeUser32:
        def GetForegroundWindow(self):
            return 1234

        def GetWindowThreadProcessId(self, hwnd, _):
            return 99

        def GetKeyboardLayout(self, tid):
            return 0x043E043E  # Malay - deliberately not in the table

    monkeypatch.setattr(layout.ctypes, "windll",
                        type("W", (), {"user32": _FakeUser32()})())
    assert layout.active_language() is None


def test_failure_is_swallowed(monkeypatch):
    class _Boom:
        def __getattr__(self, name):
            raise OSError("no window station")

    monkeypatch.setattr(layout.ctypes, "windll",
                        type("W", (), {"user32": _Boom()})())
    assert layout.active_language() is None


class _Config:
    def __init__(self, language):
        self._language = language

    def get(self, key):
        return {"language": self._language}.get(key)


def _transcriber(language):
    from transcriber import Transcriber
    from vocabulary import Vocabulary
    return Transcriber(_Config(language), Vocabulary())


def test_configured_language_is_used_when_no_override():
    assert _transcriber("ru")._language() == "ru"


def test_override_beats_configuration():
    tr = _transcriber("ru")
    tr.set_language_override("en")
    assert tr._language() == "en"


def test_clearing_the_override_restores_configuration():
    tr = _transcriber("ru")
    tr.set_language_override("en")
    tr.set_language_override(None)
    assert tr._language() == "ru"


def test_unresolved_layout_sentinel_means_auto_detect():
    """If 'layout' ever reaches the transcriber unresolved, detection failed —
    auto-detect is the safe reading, not the literal string."""
    assert _transcriber("layout")._language() is None


def test_blank_language_means_auto_detect():
    assert _transcriber("")._language() is None
