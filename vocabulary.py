"""User glossary + correction map with lightweight self-learning.

Solves the Russian/English code-switching problem (e.g. "Gemini" heard as
"джемини") across ALL providers via three layers:

1. Biasing   — a list of canonical terms fed to each engine its native way
               (faster-whisper `hotwords`, Groq/Whisper `prompt`, Gemini prompt).
2. Post-fix  — an explicit {heard -> correct} map applied to the output.
3. Learning  — `learn(old, new)` diffs the user's manual correction of the last
               phrase, auto-extracts {heard -> correct} rules AND promotes any
               Latin-script words to biasing terms. Fuzzy matching then
               generalises those rules to near-variants.

Everything is stored locally in %APPDATA%/voice-assistant/vocabulary.json.
"""

import difflib
import json
import logging
import os
import re
import string
from pathlib import Path

try:
    from rapidfuzz import fuzz, process
    _HAS_FUZZ = True
except ImportError:  # rapidfuzz optional — degrade to exact corrections only
    _HAS_FUZZ = False

logger = logging.getLogger(__name__)

VOCAB_PATH = Path(os.environ.get("APPDATA", Path.home())) / "voice-assistant" / "vocabulary.json"

_WORD_RE = re.compile(r"\w+", re.UNICODE)
_CYRILLIC = re.compile(r"[А-Яа-яЁё]")
_LATIN = re.compile(r"[A-Za-z]")

# Fuzzy: a heard token this similar (0-100) to a known correction key gets
# auto-mapped even if it wasn't corrected verbatim before. High to stay safe.
_FUZZ_CUTOFF = 85
_FUZZ_MIN_LEN = 4


def _is_latin_word(word: str) -> bool:
    core = word.strip(string.punctuation + "«»—…")
    return bool(core) and bool(_LATIN.search(core)) and not _CYRILLIC.search(core)


class Vocabulary:
    def __init__(self):
        self._terms: list[str] = []          # canonical terms, insertion order
        self._corrections: dict[str, str] = {}  # lower(heard) -> correct
        self._counts: dict[str, int] = {}    # term -> usage weight
        self._pattern_cache: list[tuple] | None = None
        self.load()

    # ------------------------------------------------------------------ #
    # Persistence
    # ------------------------------------------------------------------ #

    def load(self) -> None:
        if VOCAB_PATH.exists():
            try:
                with open(VOCAB_PATH, encoding="utf-8") as f:
                    data = json.load(f)
                self._terms = list(data.get("terms", []))
                self._corrections = {k.lower(): v for k, v in data.get("corrections", {}).items()}
                self._counts = dict(data.get("counts", {}))
                return
            except (json.JSONDecodeError, OSError, AttributeError):
                logger.warning("vocabulary.json unreadable — starting fresh")
        self._terms, self._corrections, self._counts = [], {}, {}

    def save(self) -> None:
        self._pattern_cache = None
        VOCAB_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = VOCAB_PATH.with_suffix(".json.tmp")
        payload = {"terms": self._terms, "corrections": self._corrections, "counts": self._counts}
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        os.replace(tmp, VOCAB_PATH)

    # ------------------------------------------------------------------ #
    # Layer 1 — biasing
    # ------------------------------------------------------------------ #

    def terms_string(self) -> str:
        """Comma-separated glossary, most-used first — the biasing hint."""
        ordered = sorted(self._terms, key=lambda t: self._counts.get(t, 0), reverse=True)
        return ", ".join(ordered)

    # ------------------------------------------------------------------ #
    # Layer 2 — post-processing corrections
    # ------------------------------------------------------------------ #

    def apply_corrections(self, text: str) -> str:
        if not text:
            return text
        for pattern, repl in self._patterns():
            text = pattern.sub(lambda m, r=repl: r, text)
        return self._apply_fuzzy(text)

    def _patterns(self) -> list[tuple]:
        if self._pattern_cache is None:
            cache = []
            # longer keys first so multi-word phrases win over their sub-words
            for key in sorted(self._corrections, key=len, reverse=True):
                parts = [re.escape(p) for p in key.split()]
                body = r"\s+".join(parts)
                cache.append((
                    re.compile(r"(?<!\w)" + body + r"(?!\w)", re.IGNORECASE | re.UNICODE),
                    self._corrections[key],
                ))
            self._pattern_cache = cache
        return self._pattern_cache

    def _apply_fuzzy(self, text: str) -> str:
        if not (_HAS_FUZZ and self._corrections):
            return text
        single_keys = [k for k in self._corrections if " " not in k]
        if not single_keys:
            return text

        def repl(m: re.Match) -> str:
            tok = m.group(0)
            low = tok.lower()
            if low in self._corrections or len(low) < _FUZZ_MIN_LEN:
                return tok
            best = process.extractOne(low, single_keys, scorer=fuzz.ratio,
                                      score_cutoff=_FUZZ_CUTOFF)
            return self._corrections[best[0]] if best else tok

        return _WORD_RE.sub(repl, text)

    # ------------------------------------------------------------------ #
    # Layer 3 — self-learning
    # ------------------------------------------------------------------ #

    def learn(self, old: str, new: str) -> bool:
        """Diff the user's correction; extract rules + terms. Returns True if learned."""
        old, new = (old or "").strip(), (new or "").strip()
        if not new or old == new:
            return False

        old_tok, new_tok = old.split(), new.split()
        sm = difflib.SequenceMatcher(
            a=[t.lower() for t in old_tok], b=[t.lower() for t in new_tok]
        )
        changed = False
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "replace":
                src = " ".join(old_tok[i1:i2])
                dst = " ".join(new_tok[j1:j2])
                if src and dst and (i2 - i1) <= 4 and (j2 - j1) <= 4 and src.lower() != dst.lower():
                    self._corrections[src.lower()] = dst
                    changed = True
                    for w in new_tok[j1:j2]:
                        changed |= self._maybe_add_latin_term(w)
            elif tag == "insert":
                for w in new_tok[j1:j2]:
                    changed |= self._maybe_add_latin_term(w)
        if changed:
            self.save()
            logger.info("Learned from correction; %d rules, %d terms",
                        len(self._corrections), len(self._terms))
        return changed

    def _maybe_add_latin_term(self, word: str) -> bool:
        if not _is_latin_word(word):
            return False
        term = word.strip(string.punctuation + "«»—…")
        existing = {t.lower() for t in self._terms}
        self._counts[self._canonical(term)] = self._counts.get(self._canonical(term), 0) + 1
        if term.lower() not in existing:
            self._terms.append(term)
            return True
        return False

    def _canonical(self, term: str) -> str:
        for t in self._terms:
            if t.lower() == term.lower():
                return t
        return term

    # ------------------------------------------------------------------ #
    # Editing (settings UI)
    # ------------------------------------------------------------------ #

    def terms_text(self) -> str:
        return "\n".join(self._terms)

    def corrections_text(self) -> str:
        return "\n".join(f"{k} = {v}" for k, v in self._corrections.items())

    def set_from_text(self, terms_text: str, corrections_text: str) -> None:
        self._terms = [ln.strip() for ln in terms_text.splitlines() if ln.strip()]
        corr = {}
        for ln in corrections_text.splitlines():
            if "=" in ln:
                k, v = ln.split("=", 1)
                k, v = k.strip(), v.strip()
                if k and v:
                    corr[k.lower()] = v
        self._corrections = corr
        self.save()
