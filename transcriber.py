import base64
import logging
from typing import Optional

import requests

from config import Config
from vocabulary import Vocabulary

logger = logging.getLogger(__name__)


class TranscriptionError(Exception):
    pass


class _CudaUnavailable(Exception):
    """Internal: GPU runtime libraries (cuBLAS/cuDNN) missing at inference time."""


_CUDA_MARKERS = ("cublas", "cudnn", "libcu", "cuda")

# Local models served by onnx-asr (NeMo Parakeet) instead of faster-whisper.
_PARAKEET_MODELS = {"parakeet-tdt-0.6b-v3", "parakeet-tdt-0.6b-v2"}

# Per-language priming for Whisper's `initial_prompt`: a punctuated sentence
# plus the label introducing the glossary terms. The sentence exists because
# `large-v3-turbo` drops commas and periods.
#
# Two hard rules, both learned the hard way:
#
# 1. It must be in the *target language*. Whisper reads this as preceding
#    context and continues in whatever language it finds. A Russian primer made
#    turbo **translate** Ukrainian speech into Russian — "Сьогодні гарна погода,
#    і все працює добре" came back as "Сегодня хорошая погода, и всё работает
#    хорошо". `small` resisted; the distilled turbo model did not.
# 2. It must say something nobody would plausibly dictate. Whisper treats the
#    primer as already-transcribed context, so when the speech resembles it the
#    matching sentence is silently dropped from the output. The old primers
#    ("Привет! Как дела? Сегодня хорошая погода") were exactly the kind of
#    phrases a user says.
#
# Languages without an entry get the bare term list — never a sentence in some
# other language.
_PRIMERS: dict[str, tuple[str, str]] = {
    # The «ё» is deliberate: without one in the primer, turbo returns «е»
    # everywhere and the old primer's "всё" was quietly holding that line.
    "ru": ("Пример записи: Он всё уточнил, спросил, который час, и закрыл за собой дверь.",
           "Термины"),
    "uk": ("Приклад запису: Він запитав, котра година, і зачинив за собою двері.",
           "Терміни"),
    "en": ("Sample transcript: He asked what the time was, and closed the door behind him.",
           "Terms"),
}


def _is_cuda_error(e: Exception) -> bool:
    msg = str(e).lower()
    return any(m in msg for m in _CUDA_MARKERS)


class Transcriber:
    def __init__(self, config: Config, vocabulary: Vocabulary | None = None):
        self._config = config
        self._vocab = vocabulary or Vocabulary()
        self._local_model = None       # lazily loaded faster-whisper model
        self._local_model_key = None   # (name, device, compute) the model was built with
        self._local_force_cpu = False  # set after a GPU runtime failure — stay on CPU
        self._parakeet_model = None    # lazily loaded onnx-asr Parakeet model
        self._parakeet_key = None      # model name the Parakeet engine was built with
        self._language_override: str | None = None

    def set_language_override(self, language: str | None) -> None:
        """Language resolved by the caller for the next take — see `layout.py`,
        which reads it off the active window's keyboard layout. Must be captured
        while the target window still has focus, hence the caller's job."""
        self._language_override = language

    def _language(self) -> str | None:
        """Effective language for this take; None means let the engine detect."""
        if self._language_override is not None:
            return self._language_override
        configured = self._config.get("language")
        # The 'layout' sentinel is resolved by the caller; if it reaches here
        # unresolved it means detection failed, so auto-detect.
        return None if configured == "layout" else (configured or None)

    def transcribe(self, wav_path: str) -> str:
        provider = self._config.get("provider")
        if provider == "local":
            text = self._transcribe_local(wav_path)  # no cloud fallback
            if self._config.get("punctuate"):
                from punctuation import restore
                text = restore(text, self._language() or "ru")
        elif provider == "groq":
            text = self._with_fallback(
                self._transcribe_groq, self._transcribe_gemini, wav_path,
                self._config.get("gemini_api_key"))
        else:
            text = self._with_fallback(
                self._transcribe_gemini, self._transcribe_groq, wav_path,
                self._config.get("groq_api_key"))
        # Post-processing corrections apply to every provider (Layer 2).
        return self._vocab.apply_corrections(text)

    def _with_fallback(self, primary, fallback, wav_path, fallback_key) -> str:
        try:
            return primary(wav_path)
        except TranscriptionError as e:
            if not fallback_key:
                raise
            logger.warning("Primary provider failed (%s), trying fallback", e)
            return fallback(wav_path)

    def _transcribe_gemini(self, wav_path: str) -> str:
        api_key = self._config.get("gemini_api_key")
        if not api_key:
            raise TranscriptionError("Gemini API key not set — open Settings")

        with open(wav_path, "rb") as f:
            audio_b64 = base64.b64encode(f.read()).decode("utf-8")

        language = self._language()
        lang_hint = f" The language is '{language}'." if language else ""
        terms = self._vocab.terms_string()
        term_hint = (
            " Preserve English and technical terms in their original Latin spelling "
            "(do not transliterate). Such terms may include: " + terms + "."
        ) if terms else ""
        prompt = (
            f"Transcribe the audio exactly as spoken.{lang_hint}{term_hint} "
            "Return only the transcribed text, no explanations."
        )

        payload = {
            "contents": [{
                "parts": [
                    {"inline_data": {"mime_type": "audio/wav", "data": audio_b64}},
                    {"text": prompt},
                ]
            }]
        }

        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"gemini-2.5-flash:generateContent?key={api_key}"
        )
        return self._post_gemini(url, payload)

    def _post_gemini(self, url: str, payload: dict) -> str:
        try:
            resp = requests.post(url, json=payload, timeout=30)
        except requests.ConnectionError:
            raise TranscriptionError("Network error — check connection")
        except requests.Timeout:
            raise TranscriptionError("Gemini API timeout")

        if not resp.ok:
            msg = self._extract_error(resp)
            if resp.status_code == 401:
                raise TranscriptionError("Invalid Gemini API key")
            if resp.status_code == 429:
                raise TranscriptionError("Gemini rate limit — wait a moment")
            raise TranscriptionError(f"Gemini API error {resp.status_code}: {msg}")

        try:
            text = resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
        except (KeyError, IndexError, ValueError):
            raise TranscriptionError("Unexpected Gemini response format")

        if not text:
            raise TranscriptionError("Empty transcription returned")
        logger.debug("Gemini transcription: %r", text)
        return text

    def _transcribe_groq(self, wav_path: str) -> str:
        api_key = self._config.get("groq_api_key")
        if not api_key:
            raise TranscriptionError("Groq API key not set — open Settings")

        language = self._language()

        try:
            with open(wav_path, "rb") as f:
                files = {"file": ("recording.wav", f, "audio/wav")}
                base_prompt = "Привет. Как дела? Всё хорошо! Спасибо."
                terms = self._vocab.terms_string()
                data = {
                    "model": "whisper-large-v3-turbo",
                    "response_format": "json",
                    "prompt": f"{base_prompt} {terms}" if terms else base_prompt,
                }
                if language:
                    data["language"] = language
                resp = requests.post(
                    "https://api.groq.com/openai/v1/audio/transcriptions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    files=files,
                    data=data,
                    timeout=30,
                )
        except requests.ConnectionError:
            raise TranscriptionError("Network error — check connection")
        except requests.Timeout:
            raise TranscriptionError("Groq API timeout")

        if not resp.ok:
            msg = self._extract_error(resp)
            if resp.status_code == 401:
                raise TranscriptionError("Invalid Groq API key")
            if resp.status_code == 429:
                raise TranscriptionError("Groq rate limit — wait a moment")
            if resp.status_code == 413:
                raise TranscriptionError("Recording file too large")
            raise TranscriptionError(f"Groq API error {resp.status_code}: {msg}")

        try:
            text = resp.json()["text"].strip()
        except (KeyError, ValueError):
            raise TranscriptionError("Unexpected Groq response format")

        if not text:
            raise TranscriptionError("Empty transcription returned")
        logger.debug("Groq transcription: %r", text)
        return text

    def preload(self) -> None:
        """Materialise the offline engine ahead of the first dictation.

        The model is otherwise loaded lazily on first use, which puts several
        seconds of disk and init latency in front of the very first phrase after
        a reboot — exactly when the user is least inclined to wait. Safe to call
        on a background thread; failures are logged and left for the real
        transcription path to surface properly.
        """
        if self._config.get("provider") != "local":
            return
        name = self._config.get("local_model") or "small"
        try:
            if name in _PARAKEET_MODELS:
                self._get_parakeet_model(name)
            else:
                self._get_local_model()
            logger.info("Local model %r preloaded", name)
        except Exception as e:
            logger.warning("Could not preload local model %r: %s", name, e)

    def _initial_prompt(self, language: str | None) -> str | None:
        """Priming context for Whisper: nudges it to punctuate, and carries the
        glossary terms that keep code-switching intact.

        It must be written *in the target language*. Whisper treats
        `initial_prompt` as preceding context, so it steers the output language
        as much as the style — a Russian primer dragged Ukrainian (and every
        other non-English language, and auto-detect) back into Russian, beating
        the explicit `language=` argument. Languages without a primer get the
        bare term list, which biases spelling without implying a language.
        """
        primer, terms_label = _PRIMERS.get(language or "", (None, None))
        terms = self._vocab.terms_string()

        parts = []
        if primer:
            parts.append(primer)
        if terms:
            parts.append(f"{terms_label}: {terms}." if terms_label else terms)
        return " ".join(parts) or None

    def _transcribe_local(self, wav_path: str) -> str:
        name = self._config.get("local_model") or "small"
        if name in _PARAKEET_MODELS:
            return self._transcribe_parakeet(wav_path, name)
        try:
            return self._run_local(self._get_local_model(), wav_path)
        except _CudaUnavailable as e:
            # GPU libs (cuBLAS/cuDNN) missing — fall back to CPU and retry once.
            logger.warning("Local GPU runtime unavailable (%s); switching to CPU", e)
            self._local_force_cpu = True
            self._local_model = None
            self._local_model_key = None
            try:
                return self._run_local(self._get_local_model(), wav_path)
            except Exception as e2:
                raise TranscriptionError(f"Local transcription failed: {e2}")
        except TranscriptionError:
            raise
        except Exception as e:
            raise TranscriptionError(f"Local transcription failed: {e}")

    def _run_local(self, model, wav_path: str) -> str:
        language = self._language()
        try:
            segments, _info = model.transcribe(
                wav_path,
                language=language,
                initial_prompt=self._initial_prompt(language),
                vad_filter=True,
                beam_size=5,
            )
            text = "".join(seg.text for seg in segments).strip()
        except Exception as e:
            if _is_cuda_error(e):
                raise _CudaUnavailable(str(e))
            raise
        if not text:
            raise TranscriptionError("Empty transcription returned")
        logger.debug("Local transcription: %r", text)
        return text

    def _transcribe_parakeet(self, wav_path: str, ui_name: str) -> str:
        model = self._get_parakeet_model(ui_name)
        try:
            # Parakeet (RNNT/TDT) has no prompt/hotwords hook, so Layer-1 biasing
            # doesn't apply here — corrections (Layers 2-3) still run downstream.
            text = model.recognize(wav_path)
        except Exception as e:
            raise TranscriptionError(f"Parakeet transcription failed: {e}")

        text = (text or "").strip() if isinstance(text, str) else str(text).strip()
        if not text:
            raise TranscriptionError("Empty transcription returned")
        logger.debug("Parakeet transcription: %r", text)
        return text

    def _get_parakeet_model(self, ui_name: str):
        if self._parakeet_model is not None and self._parakeet_key == ui_name:
            return self._parakeet_model

        try:
            import onnx_asr
        except ImportError:
            raise TranscriptionError(
                "onnx-asr not installed — run: pip install \"onnx-asr[cpu,hub]\"")

        onnx_id = "nemo-" + ui_name  # parakeet-tdt-0.6b-v3 -> nemo-parakeet-tdt-0.6b-v3
        logger.info("Loading Parakeet model %r via onnx-asr — "
                    "first run downloads weights (~600 MB)", onnx_id)
        try:
            model = onnx_asr.load_model(onnx_id)
        except Exception as e:
            raise TranscriptionError(f"Failed to load Parakeet model {ui_name!r}: {e}")

        self._parakeet_model = model
        self._parakeet_key = ui_name
        return model

    def _get_local_model(self):
        name = self._config.get("local_model") or "small"
        if self._local_force_cpu:
            device, compute = "cpu", "int8"
        else:
            device = self._config.get("local_device") or "auto"
            compute = self._config.get("local_compute_type") or "default"
        key = (name, device, compute)
        if self._local_model is not None and self._local_model_key == key:
            return self._local_model

        try:
            from faster_whisper import WhisperModel
        except ImportError:
            raise TranscriptionError(
                "faster-whisper not installed — run: pip install faster-whisper")

        logger.info("Loading local model %r (device=%s, compute=%s) — "
                    "first run downloads weights", name, device, compute)
        try:
            model = WhisperModel(name, device=device, compute_type=compute)
        except Exception as e:
            if device != "cpu":
                logger.warning("Local model load failed (%s); retrying on CPU/int8", e)
                try:
                    model = WhisperModel(name, device="cpu", compute_type="int8")
                    key = (name, "cpu", "int8")
                    self._local_force_cpu = True
                except Exception as e2:
                    raise TranscriptionError(f"Failed to load local model {name!r}: {e2}")
            else:
                raise TranscriptionError(f"Failed to load local model {name!r}: {e}")

        self._local_model = model
        self._local_model_key = key
        return model

    def _extract_error(self, resp: requests.Response) -> str:
        try:
            body = resp.json()
            return body.get("error", {}).get("message") or str(body)
        except ValueError:
            return resp.text[:200]
