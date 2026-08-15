import json
import os
import tempfile
from pathlib import Path


APP_VERSION = "2.6"

CONFIG_PATH = Path(os.environ.get("APPDATA", Path.home())) / "voice-assistant" / "config.json"

DEFAULTS = {
    # ── first run / interface ──────────────────────────────────────────
    "first_run_done": False,
    "ui_language": "ru",             # ru | en
    "theme": "system",               # system | light | dark
    # ── gestures ───────────────────────────────────────────────────────
    # One key drives everything: hold = dictate, double-tap = read aloud,
    # tap = stop/cancel. `hotkey_read` is only consulted when the user opts
    # out of the gesture with read_trigger="custom".
    "hotkey_dictate": ["Right Ctrl"],
    "dictation_mode": "hold",        # hold | toggle
    "read_trigger": "double_tap",    # double_tap | custom
    "hotkey_read": ["Right Ctrl"],
    # ── feedback ───────────────────────────────────────────────────────
    "show_hud": True,                # floating indicator, centre-bottom of the screen
    "play_sounds": True,
    "keep_history": True,
    "autopaste": True,               # off = only copy to clipboard
    # ── recognition ────────────────────────────────────────────────────
    "provider": "gemini",  # "gemini" | "groq" | "local"
    "gemini_api_key": "",
    "groq_api_key": "",
    # Local (faster-whisper) settings — only used when provider == "local"
    "local_model": "small",          # tiny/base/small/medium/large-v3/large-v3-turbo/distil-large-v3
    "local_device": "auto",          # auto | cpu | cuda
    "local_compute_type": "default", # default | int8 | float16 | int8_float16
    "punctuate": True,               # restore punctuation/case (local) via Silero TE
    "language": "ru",
    "audio_device": None,  # None = system default; integer = device index
    "audio_sample_rate": 16000,
    "audio_channels": 1,
    "recording_file": str(Path(tempfile.gettempdir()) / "voice_recording.wav"),
    "min_recording_bytes": 16044,
    "min_recording_duration_ms": 1000,
    "paste_delay_ms": 150,
    "show_notifications": True,
    # TTS — read-aloud settings
    "tts_engine": "piper",  # "edge" (cloud) | "piper" (local)
    # edge-tts
    "tts_voice": "ru-RU-DmitryNeural",
    "tts_rate": "+0%",     # speech speed, e.g. -25% .. +100%
    "tts_volume": "+0%",   # loudness, e.g. -50% .. +50%
    "tts_pitch": "+0Hz",   # pitch, e.g. -50Hz .. +50Hz
    # Piper (local) — RU voice + optional EN voice for English terms
    "tts_piper_voice": "ru_RU-dmitri-medium",
    "tts_piper_voice_en": "en_US-lessac-medium",
    "tts_piper_route_en": True,   # read Latin-script runs with the English voice
    "tts_piper_accent": True,     # fix Russian stress via RUAccent before synthesis
}


class Config:
    def __init__(self):
        self._data = {}
        self.load()

    def load(self) -> None:
        if CONFIG_PATH.exists():
            try:
                with open(CONFIG_PATH) as f:
                    saved = json.load(f)
                self._data = {**DEFAULTS, **saved}
                return
            except (json.JSONDecodeError, OSError):
                pass
        self._data = dict(DEFAULTS)

    def save(self) -> None:
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = CONFIG_PATH.with_suffix(".json.tmp")
        with open(tmp, "w") as f:
            json.dump(self._data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, CONFIG_PATH)

    def get(self, key: str):
        return self._data.get(key, DEFAULTS.get(key))

    def set(self, key: str, value) -> None:
        self._data[key] = value
        self.save()

    def update(self, values: dict) -> None:
        """Apply many keys with a single write — the settings dialog saves ~25
        values at once and shouldn't hit the disk once per widget."""
        self._data.update(values)
        self.save()
