"""Glossary, correction map and the self-learning diff.

These run against a temporary vocabulary file so a test run never touches the
real one in %APPDATA%.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import vocabulary  # noqa: E402
from vocabulary import Vocabulary  # noqa: E402


@pytest.fixture
def vocab(tmp_path, monkeypatch):
    monkeypatch.setattr(vocabulary, "VOCAB_PATH", tmp_path / "vocabulary.json")
    return Vocabulary()


def test_starts_empty(vocab):
    assert vocab.terms_text() == ""
    assert vocab.corrections_text() == ""


def test_exact_correction_is_applied(vocab):
    vocab.set_from_text("Gemini", "джемини = Gemini")
    assert vocab.apply_corrections("сегодня джемини работает") == "сегодня Gemini работает"


def test_correction_is_case_insensitive(vocab):
    vocab.set_from_text("", "джемини = Gemini")
    assert vocab.apply_corrections("Джемини") == "Gemini"


def test_correction_respects_word_boundaries(vocab):
    vocab.set_from_text("", "код = code")
    # 'кодекс' merely starts with the key and must survive untouched.
    assert vocab.apply_corrections("кодекс") == "кодекс"


def test_multiword_key_wins_over_its_parts(vocab):
    vocab.set_from_text("", "продукт оунер = Product Owner\nпродукт = product")
    assert vocab.apply_corrections("наш продукт оунер") == "наш Product Owner"


def test_learn_extracts_a_rule_from_an_edit(vocab):
    learned = vocab.learn("я открыл джемини", "я открыл Gemini")
    assert learned
    assert vocab.apply_corrections("снова джемини") == "снова Gemini"


def test_learn_promotes_latin_words_to_terms(vocab):
    vocab.learn("запусти грок", "запусти Groq")
    assert "Groq" in vocab.terms_text()
    assert "Groq" in vocab.terms_string()


def test_learn_ignores_a_no_op_edit(vocab):
    assert not vocab.learn("текст без изменений", "текст без изменений")
    assert not vocab.learn("что-то", "")


def test_terms_string_orders_by_usage(vocab):
    vocab.learn("а", "а Groq")
    vocab.learn("б", "б Gemini")
    vocab.learn("в", "в Gemini")
    # Gemini was reinforced twice, so it should bias ahead of Groq.
    assert vocab.terms_string().index("Gemini") < vocab.terms_string().index("Groq")


def test_learned_rules_survive_a_reload(vocab, tmp_path, monkeypatch):
    vocab.learn("джемини", "Gemini")
    monkeypatch.setattr(vocabulary, "VOCAB_PATH", tmp_path / "vocabulary.json")
    reloaded = Vocabulary()
    assert reloaded.apply_corrections("джемини") == "Gemini"


def test_set_from_text_replaces_everything(vocab):
    vocab.set_from_text("Alpha", "а = Alpha")
    vocab.set_from_text("Beta", "б = Beta")
    assert "Alpha" not in vocab.terms_text()
    assert vocab.apply_corrections("а") == "а"
    assert vocab.apply_corrections("б") == "Beta"


def test_malformed_correction_lines_are_skipped(vocab):
    vocab.set_from_text("", "no equals sign here\n = empty key\nключ = Значение")
    assert vocab.apply_corrections("ключ") == "Значение"
