import logging
import os
import time
import wave
from typing import Optional

import numpy as np
import sounddevice as sd

from config import Config

logger = logging.getLogger(__name__)


class AudioRecorder:
    def __init__(self, config: Config):
        self._config = config
        self._stream: Optional[sd.InputStream] = None
        self._frames: list[np.ndarray] = []
        self._start_time: Optional[float] = None
        self._level: float = 0.0

    def _callback(self, indata: np.ndarray, frames: int, time_info, status) -> None:
        if status:
            logger.debug("sounddevice status: %s", status)
        self._frames.append(indata.copy())
        self._level = self._rms(indata)

    @staticmethod
    def _rms(block: np.ndarray) -> float:
        """0..1 loudness of one block, for the recording indicator. Scaled so
        ordinary speech lands around 0.5 rather than hugging the floor."""
        if block.size == 0:
            return 0.0
        rms = float(np.sqrt(np.mean(np.square(block.astype(np.float32) / 32768.0))))
        return min(1.0, rms * 8.0)

    def level(self) -> float:
        """Latest input loudness, 0..1. Safe to read from the UI thread."""
        return self._level if self._stream is not None else 0.0

    def elapsed(self) -> float:
        return 0.0 if self._start_time is None else time.monotonic() - self._start_time

    def start(self) -> bool:
        if self._stream is not None:
            return False

        rate = self._config.get("audio_sample_rate")
        channels = self._config.get("audio_channels")
        device = self._config.get("audio_device")  # None or int index

        self._frames = []
        self._level = 0.0
        try:
            self._stream = sd.InputStream(
                samplerate=rate,
                channels=channels,
                dtype="int16",
                device=device,
                callback=self._callback,
            )
            self._stream.start()
            self._start_time = time.monotonic()
            logger.debug("Recording started (device=%s, rate=%d, ch=%d)", device, rate, channels)
            return True
        except Exception as e:
            self._stream = None
            logger.error("Failed to start recording: %s", e)
            raise RuntimeError(f"Microphone error: {e}")

    def stop(self) -> Optional[str]:
        if self._stream is None:
            return None

        stream = self._stream
        self._stream = None

        try:
            stream.stop()
            stream.close()
        except Exception as e:
            logger.warning("Error closing stream: %s", e)

        min_ms = self._config.get("min_recording_duration_ms")
        if self._start_time is not None:
            elapsed_ms = (time.monotonic() - self._start_time) * 1000
            self._start_time = None
            if elapsed_ms < min_ms:
                logger.warning("Recording too short (%.0f ms < %d ms), skipping", elapsed_ms, min_ms)
                return None

        if not self._frames:
            logger.warning("No audio frames captured")
            return None

        audio = np.concatenate(self._frames, axis=0)
        self._frames = []

        wav_path = self._config.get("recording_file")
        rate = self._config.get("audio_sample_rate")
        channels = self._config.get("audio_channels")

        try:
            with wave.open(wav_path, "wb") as wf:
                wf.setnchannels(channels)
                wf.setsampwidth(2)  # int16 = 2 bytes
                wf.setframerate(rate)
                wf.writeframes(audio.tobytes())
        except OSError as e:
            logger.error("Failed to write WAV: %s", e)
            return None

        size = os.path.getsize(wav_path)
        min_bytes = self._config.get("min_recording_bytes")
        if size < min_bytes:
            logger.warning("Recording too short (%d bytes), skipping", size)
            return None

        logger.debug("Recording saved: %s (%d bytes)", wav_path, size)
        return wav_path

    def discard(self) -> None:
        """Abort the take: stop capturing and drop the audio. Used by Esc."""
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception as e:
                logger.warning("Error closing stream: %s", e)
            self._stream = None
        self._frames = []
        self._start_time = None
        self._level = 0.0
        logger.debug("Recording discarded")

    def is_recording(self) -> bool:
        return self._stream is not None and self._stream.active

    def cleanup(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
