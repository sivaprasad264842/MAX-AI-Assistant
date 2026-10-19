"""Wake-word spotting.

Default: a tiny Whisper model checks the first ~2 s of each speech segment for "Hey Max"
(works for any phrase, no training needed). If a trained openWakeWord model is configured
(e.g. hey_max.onnx), frames are scored continuously instead, which uses less CPU.
"""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np

from core.text import match_wake
from voice.stt import STT

log = logging.getLogger("max.wake")


class WhisperWake:
    kind = "whisper"

    def __init__(self, stt: STT, phrases: list[str], single_pass: bool = False) -> None:
        self.stt = stt
        self.phrases = phrases
        # single_pass: the main (GPU) model transcribes the whole utterance once and the wake phrase
        # is checked in that transcript, instead of a separate early check on the first seconds.
        self.single_pass = single_pass

    def check(self, audio: np.ndarray) -> tuple[bool, str]:
        text = self.stt.transcribe(audio, prompt="Hey Max.")
        ok, rest = match_wake(text, self.phrases)
        log.debug("wake check %r -> %s", text, ok)
        return ok, rest


class OWWWake:
    """openWakeWord streaming detector (optional dependency)."""

    kind = "openwakeword"
    CHUNK = 1280  # 80 ms at 16 kHz

    def __init__(self, model_path: Path, threshold: float = 0.5) -> None:
        from openwakeword.model import Model

        self.model = Model(wakeword_models=[str(model_path)], inference_framework="onnx")
        self.threshold = threshold
        self.buf = np.zeros(0, dtype=np.int16)

    def feed(self, frame_i16: np.ndarray) -> bool:
        self.buf = np.concatenate([self.buf, frame_i16])
        hit = False
        while self.buf.size >= self.CHUNK:
            chunk, self.buf = self.buf[: self.CHUNK], self.buf[self.CHUNK:]
            scores = self.model.predict(chunk)
            if scores and max(scores.values()) >= self.threshold:
                hit = True
        return hit

    def reset(self) -> None:
        self.model.reset()
        self.buf = np.zeros(0, dtype=np.int16)
