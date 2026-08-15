import asyncio
import io
import logging
import os
import queue
import re
import threading
import time
from pathlib import Path

import numpy as np
import sounddevice as sd

from config import Config

logger = logging.getLogger(__name__)

_DEFAULT_VOICE = "ru-RU-DmitryNeural"

# Pack sentences up to this many chars per synthesis request. Small enough for
# quick first audio, large enough to avoid per-request overhead; the pipeline
# prefetches the next chunk while the current one plays, so gaps disappear.
_CHUNK_CHARS = 700

# Where local Piper voices (.onnx + .onnx.json) are cached.
PIPER_DIR = Path(os.environ.get("APPDATA", Path.home())) / "voice-assistant" / "piper_voices"

_LATIN = re.compile(r"[A-Za-z]")
_CYR = re.compile(r"[А-Яа-яЁё]")

# --- Russian stress (RUAccent) --------------------------------------------- #
# espeak-ng (used by Piper) mostly guesses stress and often errs on homographs.
# RUAccent marks stress ('+' before the vowel); we convert to a combining acute
# after the vowel, which espeak-ng honours. Loaded once, lazily, and shared.
_accentizer = None
_accentizer_lock = threading.Lock()
_accentizer_failed = False
_VOWELS = "аеёиоуыэюяАЕЁИОУЫЭЮЯ"
_ACUTE = "́"
_PLUS_VOWEL = re.compile(r"\+([" + _VOWELS + "])")


def get_accentizer():
    """Load RUAccent once (downloads ~700 MB model on first use). None on failure."""
    global _accentizer, _accentizer_failed
    if _accentizer is not None or _accentizer_failed:
        return _accentizer
    with _accentizer_lock:
        if _accentizer is None and not _accentizer_failed:
            try:
                from ruaccent import RUAccent
                a = RUAccent()
                a.load(omograph_model_size="turbo3.1", use_dictionary=True, tiny_mode=False)
                _accentizer = a
                logger.info("RUAccent loaded (turbo3.1)")
            except Exception as e:
                _accentizer_failed = True
                logger.warning("RUAccent unavailable — Russian stress off: %s", e)
    return _accentizer


def _to_acute(marked: str) -> str:
    return _PLUS_VOWEL.sub(lambda m: m.group(1) + _ACUTE, marked)


def accentize(text: str) -> str:
    """Return text with stress marks Piper honours. Degrades gracefully:
    the whole text first, then per-sentence, leaving OOV sentences unmarked."""
    acc = get_accentizer()
    if acc is None:
        return text
    try:
        return _to_acute(acc.process_all(text))
    except Exception:
        pass
    out = []
    for seg in re.split(r"([.!?…]+)", text):
        if not seg:
            continue
        try:
            out.append(_to_acute(acc.process_all(seg)))
        except Exception:
            out.append(seg)  # rare/OOV word broke the model — leave as-is
    return "".join(out)


def split_by_script(text: str) -> list[tuple[str, str]]:
    """Split text into consecutive (lang, run) segments — 'en' for Latin-script
    words, 'ru' otherwise. Whitespace/digits stay with the current run."""
    runs: list[tuple[str, str]] = []
    cur_lang: str | None = None
    cur: list[str] = []
    for tok in re.findall(r"\s+|\S+", text):
        if tok.isspace():
            cur.append(tok)
            continue
        if _LATIN.search(tok) and not _CYR.search(tok):
            lang = "en"
        elif _CYR.search(tok):
            lang = "ru"
        else:
            lang = cur_lang or "ru"  # digits/punctuation follow the current run
        if cur_lang is None:
            cur_lang = lang
        if lang != cur_lang:
            runs.append((cur_lang, "".join(cur)))
            cur, cur_lang = [], lang
        cur.append(tok)
    if cur:
        runs.append((cur_lang or "ru", "".join(cur)))
    return [(lang, t.strip()) for lang, t in runs if t.strip()]


class TTSEngine:
    def __init__(self, config: Config):
        self._config = config
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._producer: threading.Thread | None = None
        self._lock = threading.Lock()
        self._sd_stream: sd.OutputStream | None = None
        self._piper_voices: dict = {}  # name -> PiperVoice (lazy cache)

    # ------------------------------------------------------------------ #
    # Availability
    # ------------------------------------------------------------------ #

    def is_available(self, engine: str | None = None) -> tuple[bool, str]:
        engine = engine or self._config.get("tts_engine") or "edge"
        if engine == "piper":
            try:
                import piper  # noqa: F401
            except ImportError:
                return False, "piper-tts not installed — run: pip install piper-tts"
            return True, ""
        # edge
        try:
            import miniaudio  # noqa: F401
        except ImportError:
            return False, "miniaudio not installed — run: pip install miniaudio"
        try:
            import edge_tts  # noqa: F401
        except ImportError:
            return False, "edge-tts not installed — run: pip install edge-tts"
        return True, ""

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #

    def speak(self, text: str, on_done: callable) -> None:
        self._start(text, self._spec_from_config(), on_done)

    def speak_with_spec(self, text: str, spec: dict, on_done: callable) -> None:
        """Speak with an explicit spec (used to preview unsaved settings)."""
        self._start(text, spec, on_done)

    def _spec_from_config(self) -> dict:
        return {
            "engine": self._config.get("tts_engine") or "edge",
            "voice": self._config.get("tts_voice") or _DEFAULT_VOICE,
            "rate": self._config.get("tts_rate") or "+0%",
            "volume": self._config.get("tts_volume") or "+0%",
            "pitch": self._config.get("tts_pitch") or "+0Hz",
            "piper_voice": self._config.get("tts_piper_voice") or "ru_RU-dmitri-medium",
            "piper_voice_en": self._config.get("tts_piper_voice_en") or "en_US-hfc_male-medium",
            "piper_route_en": bool(self._config.get("tts_piper_route_en")),
            "piper_accent": bool(self._config.get("tts_piper_accent")),
        }

    def _start(self, text: str, spec: dict, on_done: callable) -> None:
        self.stop()
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run, args=(text, spec, on_done), daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        with self._lock:
            stream = self._sd_stream
        if stream is not None:
            try:
                stream.abort()
            except Exception:
                pass
        for t in (self._producer, self._thread):
            if t is not None:
                t.join(timeout=3)
        self._producer = None
        self._thread = None

    # ------------------------------------------------------------------ #
    # Pipeline
    # ------------------------------------------------------------------ #

    def _run(self, text: str, spec: dict, on_done: callable) -> None:
        try:
            self._play_pipeline(text, spec)
        except Exception as e:
            logger.error("TTS error: %s", e)
        if not self._stop_event.is_set():
            on_done()

    def _play_pipeline(self, text: str, spec: dict) -> None:
        chunks = self._split_text(text, _CHUNK_CHARS)
        logger.debug("TTS: engine=%s, %d chunk(s)", spec.get("engine"), len(chunks))
        if not chunks:
            return

        q: queue.Queue = queue.Queue(maxsize=3)
        SENTINEL = object()

        def producer() -> None:
            try:
                for chunk in chunks:
                    if self._stop_event.is_set():
                        return
                    try:
                        for arr, sr in self._synth(chunk, spec):
                            if self._stop_event.is_set():
                                return
                            if arr is None or arr.size == 0:
                                continue
                            while not self._stop_event.is_set():
                                try:
                                    q.put((arr, sr), timeout=0.1)
                                    break
                                except queue.Full:
                                    continue
                    except Exception as e:
                        logger.error("TTS synth error: %s", e)
                        continue
            finally:
                try:
                    q.put_nowait(SENTINEL)
                except queue.Full:
                    pass

        self._producer = threading.Thread(target=producer, daemon=True)
        self._producer.start()

        try:
            while not self._stop_event.is_set():
                try:
                    item = q.get(timeout=0.1)
                except queue.Empty:
                    if self._producer.is_alive():
                        continue
                    break
                if item is SENTINEL:
                    break
                arr, sample_rate = item
                sd.play(arr, sample_rate)
                stream = sd.get_stream()
                with self._lock:
                    self._sd_stream = stream
                while stream and stream.active:
                    if self._stop_event.is_set():
                        try:
                            stream.abort()
                        except Exception:
                            pass
                        return
                    time.sleep(0.03)
        finally:
            with self._lock:
                self._sd_stream = None

    def _synth(self, text: str, spec: dict):
        """Yield (int16 numpy array, sample_rate) pieces for a text chunk."""
        if spec.get("engine") == "piper":
            yield from self._synth_piper(text, spec)
        else:
            yield from self._synth_edge(text, spec)

    # ------------------------------------------------------------------ #
    # edge-tts backend
    # ------------------------------------------------------------------ #

    def _synth_edge(self, text: str, spec: dict):
        import miniaudio

        mp3_bytes = asyncio.run(self._edge_mp3(text, spec))
        if not mp3_bytes or self._stop_event.is_set():
            return
        try:
            decoded = miniaudio.decode(
                mp3_bytes, output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1)
        except Exception as e:
            logger.error("TTS decode error: %s", e)
            return
        yield np.frombuffer(decoded.samples, dtype=np.int16), decoded.sample_rate

    async def _edge_mp3(self, text: str, spec: dict) -> bytes:
        import edge_tts

        buf = io.BytesIO()
        communicate = edge_tts.Communicate(
            text, spec["voice"], rate=spec["rate"],
            volume=spec["volume"], pitch=spec["pitch"])
        async for chunk in communicate.stream():
            if self._stop_event.is_set():
                return b""
            if chunk["type"] == "audio":
                buf.write(chunk["data"])
        return buf.getvalue()

    # ------------------------------------------------------------------ #
    # Piper (local) backend — with RU/EN language routing
    # ------------------------------------------------------------------ #

    def _synth_piper(self, text: str, spec: dict):
        if spec.get("piper_route_en"):
            runs = split_by_script(text)
        else:
            runs = [("ru", text)]
        for lang, run_text in runs:
            if self._stop_event.is_set():
                return
            if lang == "ru" and spec.get("piper_accent"):
                run_text = accentize(run_text)  # fix Russian stress
            name = spec["piper_voice_en"] if lang == "en" else spec["piper_voice"]
            try:
                voice = self._get_piper_voice(name)
            except Exception as e:
                logger.error("Piper voice %r unavailable: %s", name, e)
                continue
            parts, sample_rate = [], 22050
            for ch in voice.synthesize(run_text):
                if self._stop_event.is_set():
                    return
                parts.append(ch.audio_int16_array)
                sample_rate = ch.sample_rate
            if parts:
                yield np.concatenate(parts), sample_rate

    def _get_piper_voice(self, name: str):
        v = self._piper_voices.get(name)
        if v is not None:
            return v
        from piper import PiperVoice
        path = PIPER_DIR / f"{name}.onnx"
        if not path.exists():
            self._download_piper_voice(name)
        logger.info("Loading Piper voice %s", name)
        v = PiperVoice.load(path)
        self._piper_voices[name] = v
        return v

    @staticmethod
    def _download_piper_voice(name: str) -> None:
        from piper import download_voices as dv
        PIPER_DIR.mkdir(parents=True, exist_ok=True)
        logger.info("Downloading Piper voice %s — first use only", name)
        dv.download_voice(name, PIPER_DIR)

    # ------------------------------------------------------------------ #
    # Text chunking
    # ------------------------------------------------------------------ #

    def _split_text(self, text: str, max_chars: int) -> list[str]:
        """
        Pack sentences into chunks of up to ``max_chars`` (not one chunk per
        sentence). Short/medium text becomes a single request → no mid-text
        gaps; long text yields a few large chunks that the pipeline prefetches.
        A single over-long sentence is hard-split.
        """
        sentence_regex = re.compile(r'[^.!?…]+[.!?…]+(?:\s+|$)|[^.!?…]+$', re.UNICODE)
        sentences = [m.group(0).strip() for m in sentence_regex.finditer(text)]
        sentences = [s for s in sentences if s]
        if not sentences:
            stripped = text.strip()
            return [stripped] if stripped else []

        chunks: list[str] = []
        current = ""
        for s in sentences:
            if len(s) > max_chars:
                if current:
                    chunks.append(current)
                    current = ""
                while len(s) > max_chars:
                    chunks.append(s[:max_chars])
                    s = s[max_chars:]
                current = s
            elif not current:
                current = s
            elif len(current) + 1 + len(s) <= max_chars:
                current += " " + s
            else:
                chunks.append(current)
                current = s
        if current:
            chunks.append(current)
        return chunks
