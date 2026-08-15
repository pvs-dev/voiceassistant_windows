"""Speech language taken from the keyboard layout of the active window.

Windows tracks the input language *per window*, not globally — so asking the
foreground window's thread which layout it has answers exactly the right
question: "what language was I about to type in here?". People already flip the
layout before writing, so dictation can ride along on that habit instead of
adding a setting to remember.

This reports the layout, not the intent: dictating an English term while the
Russian layout is active still biases towards Russian. That case is what the
vocabulary layer in `vocabulary.py` exists for.
"""

import ctypes
import logging

logger = logging.getLogger(__name__)

# Windows primary language id (low 10 bits of the LANGID) -> ISO 639-1.
# Only languages the recognition backends actually handle well are listed;
# anything else falls back to automatic detection.
_PRIMARY_LANGS = {
    0x09: "en", 0x19: "ru", 0x22: "uk", 0x07: "de", 0x0C: "fr",
    0x0A: "es", 0x10: "it", 0x15: "pl", 0x16: "pt", 0x1F: "tr",
    0x04: "zh", 0x11: "ja", 0x12: "ko", 0x0D: "he", 0x01: "ar",
    0x13: "nl", 0x1D: "sv", 0x0E: "hu", 0x05: "cs",
}


def active_language() -> str | None:
    """ISO code for the foreground window's keyboard layout, or None if the
    layout is unknown / unreadable (caller should fall back to auto-detect)."""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        # Thread id of 0 means "the calling thread", which would report *our*
        # layout — useless here, so treat it as unknown.
        tid = user32.GetWindowThreadProcessId(hwnd, None)
        if not tid:
            return None
        hkl = user32.GetKeyboardLayout(tid)
        if not hkl:
            return None
        primary = hkl & 0x3FF
        lang = _PRIMARY_LANGS.get(primary)
        if lang is None:
            logger.debug("Unmapped keyboard layout 0x%04x", hkl & 0xFFFF)
        return lang
    except Exception:
        logger.debug("Could not read the keyboard layout", exc_info=True)
        return None
