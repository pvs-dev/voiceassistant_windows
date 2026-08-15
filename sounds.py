import io
import math
import random
import struct
import wave

import numpy as np
import sounddevice as sd

_RATE = 22050


def _make_click(freq: float, decay: float, duration_ms: int, volume: float = 0.6) -> bytes:
    n = int(_RATE * duration_ms / 1000)
    buf = io.BytesIO()
    rng = random.Random(42)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(_RATE)
        frames = bytearray()
        for i in range(n):
            t = i / _RATE
            env = math.exp(-decay * t)
            noise = rng.uniform(-1.0, 1.0)
            tone = math.sin(2 * math.pi * freq * t)
            sample = env * (0.55 * noise + 0.45 * tone)
            val = int(32767 * volume * sample)
            frames += struct.pack("<h", max(-32767, min(32767, val)))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


_START_WAV = _make_click(freq=900, decay=220, duration_ms=30)
_STOP_WAV  = _make_click(freq=600, decay=260, duration_ms=28)


def _play(wav_data: bytes) -> None:
    try:
        buf = io.BytesIO(wav_data)
        with wave.open(buf, "rb") as wf:
            frames = wf.readframes(wf.getnframes())
        arr = np.frombuffer(frames, dtype=np.int16)
        sd.play(arr, _RATE)
    except Exception:
        pass


def play_start() -> None:
    _play(_START_WAV)


def play_stop() -> None:
    _play(_STOP_WAV)
