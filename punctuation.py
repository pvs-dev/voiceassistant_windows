"""Punctuation + capitalization restoration for Russian (offline, via RUPunct).

Whisper's distilled `large-v3-turbo` (the fast CPU choice) often returns Russian
without commas/periods and without sentence splits. RUPunct is a Russian
token-classification model on the Hugging Face Hub that predicts, per word, the
trailing punctuation and whether to capitalize. Loaded once, lazily, and applied
to the transcription as a post-process.

(Silero TE would be the obvious choice but its weights host, models.silero.ai,
is frequently unreachable; RUPunct lives on HF, which the app already uses.)
"""

import logging
import re
import threading

logger = logging.getLogger(__name__)

MODEL_NAME = "RUPunct/RUPunct_big"

# RUPunct expects text WITHOUT punctuation and re-adds it; feeding already-
# punctuated text (Whisper now punctuates a bit) doubles marks (".." ",,").
_STRIP_PUNCT = re.compile(r"[.,!?;:…—]+")
_HYPHEN_SPACES = re.compile(r"\s*-\s*")

_classifier = None
_load_lock = threading.Lock()
_load_failed = False

# label suffix -> trailing text. UPPER_* labels also capitalize the token.
_SUFFIX = {
    "O": "", "PERIOD": ".", "COMMA": ",", "QUESTION": "?", "TIRE": " —",
    "DVOETOCHIE": ":", "VOSKL": "!", "PERIODCOMMA": ";", "DEFIS": "-",
    "MNOGOTOCHIE": "...", "QUESTIONVOSKL": "?!",
}


def is_available() -> bool:
    try:
        import torch  # noqa: F401
        import transformers  # noqa: F401
    except ImportError:
        return False
    return True


def _get_classifier():
    global _classifier, _load_failed
    if _classifier is not None or _load_failed:
        return _classifier
    with _load_lock:
        if _classifier is None and not _load_failed:
            try:
                import torch  # noqa: F401 — RUPunct needs torch; bail early if absent
            except ImportError:
                _load_failed = True
                logger.info("torch not installed — punctuation restore disabled")
                return None
            try:
                from transformers import pipeline, AutoTokenizer
                tk = AutoTokenizer.from_pretrained(
                    MODEL_NAME, strip_accents=False, add_prefix_space=True)
                _classifier = pipeline("ner", model=MODEL_NAME, tokenizer=tk,
                                       aggregation_strategy="first")
                logger.info("RUPunct loaded (%s)", MODEL_NAME)
            except Exception as e:
                _load_failed = True
                logger.warning("RUPunct unavailable — punctuation restore off: %s", e)
    return _classifier


def _process_token(token: str, label: str) -> str:
    if label.startswith("UPPER_TOTAL"):
        token = token.upper()
    elif label.startswith("UPPER"):
        token = token[:1].upper() + token[1:]
    key = label.split("_", 1)[1] if "_" in label else "O"
    return token + _SUFFIX.get(key, "")


def restore(text: str, language: str | None) -> str:
    """Return Russian text with restored punctuation/case. Falls back on error."""
    if not text or not text.strip():
        return text
    if (language or "ru").lower() != "ru":
        return text  # RUPunct is Russian-only
    clf = _get_classifier()
    if clf is None:
        return text
    try:
        # Strip existing punctuation so RUPunct doesn't double it.
        cleaned = _STRIP_PUNCT.sub(" ", text)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if not cleaned:
            return text
        preds = clf(cleaned)
        out = ""
        for p in preds:
            w = p["word"].strip()
            if not w:
                continue
            piece = _process_token(w, p["entity_group"])
            if not out:
                out = piece
            elif out.endswith("-"):
                out += piece          # hyphen connects: "как-то", no spaces
            else:
                out += " " + piece
        out = _HYPHEN_SPACES.sub("-", out)  # "как - то" -> "как-то"
        return out.strip() or text
    except Exception as e:
        logger.warning("Punctuation restore failed: %s", e)
        return text
