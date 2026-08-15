"""Whisper priming prompts.

Regression cover for a bug that made `large-v3-turbo` *translate* Ukrainian
speech into Russian: every non-English language got a Russian primer, and
Whisper reads `initial_prompt` as preceding context, so it carried on in the
primer's language. The distilled turbo model was far more susceptible than
`small`, which is why it survived casual testing.
"""

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from transcriber import _PRIMERS, Transcriber  # noqa: E402
from vocabulary import Vocabulary  # noqa: E402

CYRILLIC = re.compile(r"[а-яёіїєґ]", re.IGNORECASE)
UKRAINIAN_ONLY = re.compile(r"[іїєґ]", re.IGNORECASE)
RUSSIAN_ONLY = re.compile(r"[ыэъё]", re.IGNORECASE)
LATIN = re.compile(r"[a-z]", re.IGNORECASE)


class _Config:
    def __init__(self, language=None):
        self._language = language

    def get(self, key):
        return {"language": self._language}.get(key)


def _transcriber(language=None, terms=""):
    vocab = Vocabulary()
    vocab.set_from_text(terms, "")
    tr = Transcriber(_Config(language), vocab)
    return tr


@pytest.fixture(autouse=True)
def isolated_vocab(tmp_path, monkeypatch):
    import vocabulary
    monkeypatch.setattr(vocabulary, "VOCAB_PATH", tmp_path / "vocabulary.json")


def test_russian_primer_is_russian():
    primer, _ = _PRIMERS["ru"]
    assert RUSSIAN_ONLY.search(primer), "needs a Russian-only letter"
    assert not UKRAINIAN_ONLY.search(primer)


def test_ukrainian_primer_is_ukrainian():
    primer, _ = _PRIMERS["uk"]
    assert UKRAINIAN_ONLY.search(primer), "needs a Ukrainian-only letter"
    assert not RUSSIAN_ONLY.search(primer)


def test_english_primer_has_no_cyrillic():
    primer, _ = _PRIMERS["en"]
    assert LATIN.search(primer)
    assert not CYRILLIC.search(primer)


@pytest.mark.parametrize("language", sorted(_PRIMERS))
def test_every_primer_demonstrates_punctuation(language):
    """The primer's whole job is nudging turbo to punctuate."""
    primer, _ = _PRIMERS[language]
    assert "," in primer and primer.rstrip().endswith(".")


@pytest.mark.parametrize("language", sorted(_PRIMERS))
def test_primer_is_not_something_a_user_would_dictate(language):
    """Whisper treats the primer as already-transcribed context, so speech that
    resembles it gets dropped from the output. Guard the specific phrases that
    caused that, and keep primers long enough to be distinctive."""
    primer, _ = _PRIMERS[language]
    lowered = primer.lower()
    for banned in ("как дела", "привет", "hello", "how are you",
                   "хорошая погода", "гарна погода", "як справи"):
        assert banned not in lowered, f"{banned!r} is a plausible dictation"
    assert len(primer.split()) >= 8


def test_prompt_for_ukrainian_carries_no_russian():
    """The actual bug: a Russian sentence reaching a Ukrainian transcription."""
    prompt = _transcriber("uk")._initial_prompt("uk")
    assert not RUSSIAN_ONLY.search(prompt)
    assert UKRAINIAN_ONLY.search(prompt)


def test_unknown_language_gets_no_foreign_sentence():
    """German has no primer; it must get terms only, never someone else's."""
    prompt = _transcriber("de", terms="Gemini\nGroq")._initial_prompt("de")
    assert prompt is not None
    assert not CYRILLIC.search(prompt)
    assert "Gemini" in prompt and "Groq" in prompt


def test_unknown_language_without_terms_gets_no_prompt():
    assert _transcriber("de")._initial_prompt("de") is None


def test_auto_detect_gets_no_primer():
    """language=None means 'let Whisper decide' — a primer would decide for it."""
    assert _transcriber()._initial_prompt(None) is None


def test_terms_are_appended_in_the_matching_language():
    prompt = _transcriber("uk", terms="Gemini")._initial_prompt("uk")
    assert "Терміни: Gemini." in prompt
    prompt_ru = _transcriber("ru", terms="Gemini")._initial_prompt("ru")
    assert "Термины: Gemini." in prompt_ru


def test_russian_primer_keeps_yo():
    """Without a «ё» in the primer, turbo returns «е» everywhere — the old
    primer was holding that line by accident via the word "всё"."""
    primer, _ = _PRIMERS["ru"]
    assert "ё" in primer
