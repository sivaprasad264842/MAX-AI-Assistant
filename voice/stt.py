"""Speech-to-text with faster-whisper (GPU when available, CPU fallback)."""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path

import numpy as np

log = logging.getLogger("max.stt")


def _source(name: str, models_dir: Path) -> str:
    local = models_dir / "whisper" / name
    return str(local) if (local / "model.bin").exists() else name


class STT:
    def __init__(self, name: str, models_dir: Path, device: str = "cpu", compute_type: str = "int8",
                 language: str | None = "en", cpu_threads: int | None = None, cpu_fallback: str | None = None,
                 cuda_dirs: list[Path] | None = None) -> None:
        from faster_whisper import WhisperModel

        threads = cpu_threads or max(2, (os.cpu_count() or 4) // 2)
        self.language = language
        self.lock = threading.Lock()
        root = str(models_dir / "whisper")
        if device == "cuda":
            try:
                from voice.cuda import add_cuda_dirs

                add_cuda_dirs(cuda_dirs)
                self.model = WhisperModel(_source(name, models_dir), device="cuda", compute_type=compute_type,
                                          download_root=root)
                # CUDA/cuDNN DLLs load lazily: run once now so a failure falls back here, not mid-conversation.
                list(self.model.transcribe(np.zeros(16000, dtype=np.float32), language="en", beam_size=1)[0])
                self.name, self.device = name, "cuda"
                return
            except Exception as e:  # noqa: BLE001
                fb = cpu_fallback or name
                log.warning("whisper %s on GPU unavailable (%s); using %s on CPU", name, e, fb)
                name = fb
        self.model = WhisperModel(_source(name, models_dir), device="cpu", compute_type="int8",
                                  cpu_threads=threads, download_root=root)
        self.name, self.device = name, "cpu"

    def transcribe(self, audio: np.ndarray, prompt: str | None = None) -> str:
        """audio: float32 mono 16 kHz in [-1, 1]."""
        if audio.size < 16000 * 0.3:
            return ""
        t0 = time.perf_counter()
        with self.lock:
            segments, _info = self.model.transcribe(
                audio, language=self.language, beam_size=1, best_of=1, temperature=0.0,
                condition_on_previous_text=False, without_timestamps=True, vad_filter=False,
                initial_prompt=prompt,
            )
            parts = []
            for s in segments:
                if s.no_speech_prob > 0.6 and s.avg_logprob < -1.0:
                    continue  # likely hallucinated text over noise
                parts.append(s.text)
        text = " ".join(p.strip() for p in parts).strip()
        log.info("stt %s/%s: %.1fs audio in %.2fs: %r", self.name, self.device, audio.size / 16000,
                 time.perf_counter() - t0, text[:80])
        return text
