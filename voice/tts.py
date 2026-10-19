"""Text-to-speech with Kokoro (ONNX, CPU)."""
from __future__ import annotations

import logging
import re
import threading
import time
from pathlib import Path

import numpy as np

log = logging.getLogger("max.tts")
SAMPLE_RATE = 24000
_LANG = {"a": "en-us", "b": "en-gb", "h": "hi", "e": "es", "f": "fr-fr", "i": "it", "j": "ja", "p": "pt-br", "z": "cmn"}
_DEVANAGARI = re.compile(r"[ऀ-ॿ]")


class TTS:
    sample_rate = SAMPLE_RATE

    def __init__(self, model_path: Path, voices_path: Path, voice: str = "am_michael", speed: float = 1.0) -> None:
        from kokoro_onnx import Kokoro

        if not model_path.exists() or not voices_path.exists():
            raise FileNotFoundError(f"Kokoro files missing in {model_path.parent}. Run: max download")
        self.kokoro = Kokoro(str(model_path), str(voices_path))
        self.voices = set(self.kokoro.get_voices())
        if voice not in self.voices:
            log.warning("voice %s not found; using af_heart", voice)
            voice = "af_heart" if "af_heart" in self.voices else sorted(self.voices)[0]
        self.voice = voice
        self.speed = speed
        self.lock = threading.Lock()

    def synth(self, text: str, voice: str | None = None) -> np.ndarray:
        """Return int16 mono PCM at 24 kHz."""
        text = text.strip()
        if not text:
            return np.zeros(0, dtype=np.int16)
        v = voice or self.voice
        if _DEVANAGARI.search(text):
            hv = next((x for x in ("hm_omega", "hf_alpha", "hm_psi", "hf_beta") if x in self.voices), None)
            if hv:
                v = hv
        lang = _LANG.get(v[0], "en-us")
        t0 = time.perf_counter()
        with self.lock:
            samples, sr = self.kokoro.create(text, voice=v, speed=self.speed, lang=lang)
        samples = np.asarray(samples, dtype=np.float32).reshape(-1)
        if sr != SAMPLE_RATE and samples.size:
            n = int(samples.size * SAMPLE_RATE / sr)
            samples = np.interp(np.linspace(0, samples.size - 1, n), np.arange(samples.size), samples)
        log.debug("tts %.2fs for %d chars", time.perf_counter() - t0, len(text))
        return (np.clip(samples, -1, 1) * 32767).astype(np.int16)
