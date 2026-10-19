"""Laptop microphone input and speaker output via sounddevice (PortAudio)."""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections import deque
from typing import Awaitable, Callable

import numpy as np

log = logging.getLogger("max.audio")
IN_SR = 16000
OUT_SR = 24000


def _device(spec: str | int | None, kind: str) -> int | None:
    if spec is None or spec == "":
        return None
    import sounddevice as sd

    if isinstance(spec, int) or str(spec).isdigit():
        return int(spec)
    for i, d in enumerate(sd.query_devices()):
        if str(spec).lower() in d["name"].lower() and d[f"max_{kind}_channels"] > 0:
            return i
    log.warning("audio device %r not found, using default", spec)
    return None


def _resample(x: np.ndarray, src: int, dst: int) -> np.ndarray:
    if src == dst or x.size == 0:
        return x
    n = int(round(x.size * dst / src))
    xf = x.astype(np.float32)
    if dst < src:  # crude low-pass before decimation
        k = max(1, int(round(src / dst)))
        xf = np.convolve(xf, np.ones(k, dtype=np.float32) / k, mode="same")
    y = np.interp(np.linspace(0, x.size - 1, n), np.arange(x.size), xf)
    return np.clip(y, -32768, 32767).astype(np.int16)


class LocalSink:
    sample_rate = OUT_SR

    def __init__(self, device: str | int | None = None) -> None:
        import sounddevice as sd

        self._buf: deque[np.ndarray] = deque()
        self._cur = np.zeros(0, dtype=np.int16)
        self._lock = threading.Lock()
        self._last_out = 0.0
        dev = _device(device, "output")
        try:
            self.stream = sd.OutputStream(samplerate=OUT_SR, channels=1, dtype="int16", device=dev,
                                          callback=self._cb, latency="low")
            self.rate = OUT_SR
        except Exception:  # noqa: BLE001 - device doesn't support 24 kHz
            info = sd.query_devices(dev, "output")
            self.rate = int(info["default_samplerate"])
            self.stream = sd.OutputStream(samplerate=self.rate, channels=1, dtype="int16", device=dev,
                                          callback=self._cb, latency="low")
        self.stream.start()

    def _cb(self, outdata, frames, _time, _status) -> None:  # noqa: ANN001 - PortAudio thread
        out = outdata[:, 0]
        filled = 0
        with self._lock:
            while filled < frames:
                if self._cur.size == 0:
                    if not self._buf:
                        break
                    self._cur = self._buf.popleft()
                take = min(frames - filled, self._cur.size)
                out[filled:filled + take] = self._cur[:take]
                self._cur = self._cur[take:]
                filled += take
        if filled:
            self._last_out = time.monotonic()
        out[filled:] = 0

    async def play(self, pcm: np.ndarray) -> None:
        pcm = _resample(pcm, OUT_SR, self.rate)
        with self._lock:
            self._buf.append(pcm)

    async def stop(self) -> None:
        with self._lock:
            self._buf.clear()
            self._cur = np.zeros(0, dtype=np.int16)

    def busy(self) -> bool:
        with self._lock:
            pending = bool(self._buf) or self._cur.size > 0
        return pending or time.monotonic() - self._last_out < 0.15

    def close(self) -> None:
        try:
            self.stream.stop()
            self.stream.close()
        except Exception:  # noqa: BLE001
            pass


class LocalMic:
    """Streams 16 kHz int16 mono frames from the laptop mic into an async callback."""

    def __init__(self, on_audio: Callable[[bytes], Awaitable[None]], device: str | int | None = None) -> None:
        self.on_audio = on_audio
        self.device = _device(device, "input")
        self.q: asyncio.Queue[bytes] = asyncio.Queue(maxsize=200)
        self.loop: asyncio.AbstractEventLoop | None = None
        self.stream = None
        self.rate = IN_SR
        self._task: asyncio.Task | None = None

    def _cb(self, indata, _frames, _time, status) -> None:  # noqa: ANN001 - PortAudio thread
        data = indata[:, 0].copy()
        if self.rate != IN_SR:
            data = _resample(data, self.rate, IN_SR)
        if self.loop is not None:
            self.loop.call_soon_threadsafe(self._put, data.tobytes())

    def _put(self, b: bytes) -> None:
        if self.q.full():  # consumer is behind (e.g. CPU spike): drop the oldest audio
            try:
                self.q.get_nowait()
            except asyncio.QueueEmpty:
                pass
        self.q.put_nowait(b)

    async def start(self) -> None:
        import sounddevice as sd

        self.loop = asyncio.get_running_loop()
        try:
            self.stream = sd.InputStream(samplerate=IN_SR, channels=1, dtype="int16", blocksize=512,
                                         device=self.device, callback=self._cb)
            self.rate = IN_SR
        except Exception:  # noqa: BLE001
            info = sd.query_devices(self.device, "input")
            self.rate = int(info["default_samplerate"])
            self.stream = sd.InputStream(samplerate=self.rate, channels=1, dtype="int16",
                                         blocksize=int(self.rate * 0.032), device=self.device, callback=self._cb)
        self.stream.start()
        self._task = asyncio.create_task(self._pump(), name="local-mic")
        log.info("laptop mic open (%s Hz)", self.rate)

    async def _pump(self) -> None:
        while True:
            b = await self.q.get()
            try:
                await self.on_audio(b)
            except Exception as e:  # noqa: BLE001
                log.warning("voice frame error: %s", e)

    async def close(self) -> None:
        if self._task:
            self._task.cancel()
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:  # noqa: BLE001
                pass
