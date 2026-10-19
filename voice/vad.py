"""Voice activity detection: Silero VAD (ONNX) with an energy-based fallback."""
from __future__ import annotations

import logging
import threading
from pathlib import Path

import numpy as np

log = logging.getLogger("max.vad")
FRAME = 512          # samples per frame at 16 kHz (32 ms)
SR = 16000


class SileroModel:
    """Shared ONNX session; each audio stream gets its own SileroStream state."""

    def __init__(self, path: Path) -> None:
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        opts.log_severity_level = 3
        self.sess = ort.InferenceSession(str(path), sess_options=opts, providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.sess.get_inputs()}
        if not {"input", "state", "sr"} <= self.inputs:
            raise RuntimeError(f"unsupported Silero VAD model inputs: {self.inputs}")
        self.lock = threading.Lock()

    def stream(self) -> "SileroStream":
        return SileroStream(self)


class SileroStream:
    CONTEXT = 64

    def __init__(self, model: SileroModel) -> None:
        self.m = model
        self.reset()

    def reset(self) -> None:
        self.state = np.zeros((2, 1, 128), dtype=np.float32)
        self.context = np.zeros((1, self.CONTEXT), dtype=np.float32)

    def prob(self, frame: np.ndarray) -> float:
        x = np.concatenate([self.context, frame.reshape(1, -1).astype(np.float32)], axis=1)
        out, self.state = self.m.sess.run(None, {"input": x, "state": self.state, "sr": np.array(SR, dtype=np.int64)})
        self.context = x[:, -self.CONTEXT:]
        return float(out.reshape(-1)[0])


class EnergyStream:
    """Fallback: adaptive RMS threshold. Less accurate, but needs no model."""

    def __init__(self) -> None:
        self.floor = 0.003

    def reset(self) -> None:
        pass

    def prob(self, frame: np.ndarray) -> float:
        rms = float(np.sqrt(np.mean(frame.astype(np.float32) ** 2)) + 1e-9)
        self.floor = 0.995 * self.floor + 0.005 * min(rms, self.floor * 3)
        return float(np.clip((rms / max(self.floor, 1e-4) - 2.0) / 4.0, 0.0, 1.0))


class VADFactory:
    def __init__(self, path: Path) -> None:
        self.model: SileroModel | None = None
        if path.exists():
            try:
                self.model = SileroModel(path)
            except Exception as e:  # noqa: BLE001
                log.warning("Silero VAD failed to load (%s); using energy VAD", e)
        else:
            log.warning("Silero VAD model missing at %s; using energy VAD", path)

    @property
    def kind(self) -> str:
        return "silero" if self.model else "energy"

    def stream(self):  # noqa: ANN201
        return self.model.stream() if self.model else EnergyStream()
