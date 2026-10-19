"""A conversation session for one connected device (or the laptop mic).

Handles typed chat, the voice state machine (wake word -> listen -> think -> speak),
barge-in, spoken/typed confirmations and streamed TTS.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Protocol

import numpy as np

from core.agent import Turn
from core.text import SpeechChunker, match_wake, parse_confirmation
from voice.vad import FRAME, SR

if TYPE_CHECKING:
    from core.app import Max
    from tools.registry import Tool

log = logging.getLogger("max.session")
Emit = Callable[[dict[str, Any]], Awaitable[None]]
STOP_WORDS = {"stop", "cancel", "shut up", "quiet", "be quiet", "never mind", "nevermind", "enough", "that's enough",
              "stop talking", "ok stop", "okay stop", "max stop"}


class AudioSink(Protocol):
    sample_rate: int

    async def play(self, pcm: np.ndarray) -> None: ...
    async def stop(self) -> None: ...
    def busy(self) -> bool: ...


@dataclass
class Segment:
    kind: str                      # "command" | "wake" | "barge_wake"
    frames: list[np.ndarray]
    started: float
    silence: int = 0
    wake_task: asyncio.Task | None = None

    @property
    def seconds(self) -> float:
        return len(self.frames) * FRAME / SR


@dataclass(eq=False)  # identity equality/hash: sessions live in sets
class Session:
    app: "Max"
    device: str
    platform: str
    emit_raw: Emit
    sink: AudioSink | None = None
    local: bool = False                 # laptop mic/speakers (no echo cancellation)
    conv_id: str | None = None
    speak_text_replies: bool = False
    mode: str = "off"                   # voice: off | handsfree | tap
    state: str = "idle"
    oww: Any = None
    conv_provider: Callable[[], str] | None = None   # e.g. rolling voice conversation for the laptop mic
    follow_until: float = 0.0
    seg: Segment | None = None
    turn: asyncio.Task | None = None
    confirm_id: str | None = None
    _pending: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    _preroll: deque = field(default_factory=lambda: deque(maxlen=10))
    _speech_run: int = 0
    _gen: int = 0
    _last_busy: float = 0.0
    _oww_hit: float = 0.0
    _tasks: set = field(default_factory=set)

    def __post_init__(self) -> None:
        vc = self.app.cfg.voice
        self.vad = self.app.voice.vad_stream()
        self.thr = vc.vad_threshold
        self.end_frames = max(1, int(vc.end_silence_ms / 1000 * SR / FRAME))
        self.barge_in = vc.barge_in_local if self.local else vc.barge_in_remote
        self.tts_q: asyncio.Queue[tuple[int, str]] = asyncio.Queue()
        self._speaker = asyncio.create_task(self._speaker_loop(), name=f"speaker-{self.device}")

    # ---- plumbing --------------------------------------------------------
    async def emit(self, ev: dict[str, Any]) -> None:
        ev = {**ev, "source": self.device}
        if self.conv_id and "conversation_id" not in ev:
            ev["conversation_id"] = self.conv_id
        try:
            await self.emit_raw(ev)
        except Exception as e:  # noqa: BLE001 - a closed socket must not break the turn
            log.debug("emit failed: %s", e)

    def _spawn(self, coro: Awaitable[Any]) -> asyncio.Task:
        t = asyncio.ensure_future(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)
        t.add_done_callback(_log_task_error)
        return t

    async def _set_state(self, s: str) -> None:
        if s != self.state:
            self.state = s
            await self.emit({"type": "voice_state", "state": s})

    def turn_active(self) -> bool:
        return self.turn is not None and not self.turn.done()

    def can_speak(self) -> bool:
        return self.sink is not None and self.app.voice.tts is not None

    async def close(self) -> None:
        self._gen += 1
        self.mode = "off"
        if self.turn_active():
            self.turn.cancel()  # type: ignore[union-attr]
        self._speaker.cancel()
        for t in list(self._tasks):
            t.cancel()
        self.app.cancel_confirm(self.confirm_id)

    # ---- conversation ----------------------------------------------------
    async def ensure_conversation(self, channel: str) -> str:
        if self.conv_provider is not None:
            cid = self.conv_provider()
            if cid != self.conv_id:
                self.conv_id = cid
                await self.emit({"type": "conversation", "id": cid})
            return cid
        if self.conv_id and self.app.store.get_conversation(self.conv_id):
            return self.conv_id
        self.conv_id = self.app.store.create_conversation(channel=channel, device=self.device)
        await self.emit({"type": "conversation", "id": self.conv_id})
        return self.conv_id

    # ---- text turns ------------------------------------------------------
    async def text_turn(self, text: str, speak: bool | None = None) -> None:
        text = text.strip()
        if not text:
            return
        if self.confirm_id and self.app.has_confirm(self.confirm_id):
            ans = parse_confirmation(text, strict=False)
            self.app.resolve_confirm(self.confirm_id, bool(ans))
            return
        if self.turn_active():
            await self.interrupt()
        speak = self.speak_text_replies if speak is None else speak
        self.turn = self._spawn(self._turn(text, channel="text", speak=speak and self.can_speak()))

    # ---- voice control ---------------------------------------------------
    async def set_voice_mode(self, mode: str) -> None:
        if mode not in ("off", "handsfree", "tap"):
            return
        self.mode = mode
        self.seg = None
        self._speech_run = 0
        self._pending = np.zeros(0, dtype=np.int16)
        self.vad = self.app.voice.vad_stream()  # picks up Silero once the voice stack has loaded
        if mode == "tap":
            self.follow_until = time.time() + 8
        if self.oww is not None:
            self.oww.reset()
        await self._set_state("listening" if mode != "off" else "idle")

    async def ptt_end(self) -> None:
        """Client released push-to-talk: finish the current utterance now."""
        if self.seg is not None:
            seg, self.seg = self.seg, None
            seg.kind = "command"
            self._spawn(self._finish(seg))

    async def feed(self, pcm: bytes) -> None:
        if self.mode == "off" or not pcm:
            return
        x = np.frombuffer(pcm[: len(pcm) - len(pcm) % 2], dtype=np.int16)
        self._pending = np.concatenate([self._pending, x]) if self._pending.size else x
        while self._pending.size >= FRAME:
            frame, self._pending = self._pending[:FRAME], self._pending[FRAME:]
            await self._frame(frame)
        if (self.mode == "tap" and self.seg is None and not self.turn_active() and not self._busy()
                and self.confirm_id is None and time.time() > self.follow_until):
            await self.set_voice_mode("off")
            await self.emit({"type": "mic", "open": False})

    def _busy(self) -> bool:
        b = self.sink is not None and self.sink.busy()
        if b:
            self._last_busy = time.time()
        return b

    async def _frame(self, fi16: np.ndarray) -> None:
        f = fi16.astype(np.float32) / 32768.0
        try:
            speech = self.vad.prob(f) >= self.thr
        except Exception as e:  # noqa: BLE001
            log.warning("vad error: %s", e)
            return
        now = time.time()
        if self.oww is not None and self.mode == "handsfree" and self.oww.feed(fi16):
            self._oww_hit = now
        if self.seg is None:
            self._preroll.append(f)
            speaking = self._busy()
            # Local speakers echo into the mic for a moment after MAX stops talking.
            if self.local and not speaking and now - self._last_busy < 0.4:
                speech = False
            self._speech_run = self._speech_run + 1 if speech else 0
            need = 8 if (speaking and self.barge_in == "vad") else 3
            if self._speech_run < need:
                return
            kind = self._segment_kind(speaking)
            self._speech_run = 0
            if kind is None:
                return
            if kind == "barge":
                await self.interrupt()
                kind = "command"
            self.seg = Segment(kind, list(self._preroll), now)
            self._preroll.clear()
            if kind == "command":
                await self._set_state("listening")
            return
        seg = self.seg
        seg.frames.append(f)
        seg.silence = 0 if speech else seg.silence + 1
        if (seg.kind != "command" and seg.wake_task is None and self.oww is None and seg.seconds >= 1.8
                and not self._single_pass()):
            seg.wake_task = self._spawn(self._wake_check(seg))  # early check while the user keeps talking
        if seg.silence >= self.end_frames or seg.seconds >= self.app.cfg.voice.max_utterance_s:
            self.seg = None
            self._spawn(self._finish(seg))

    def _segment_kind(self, speaking: bool) -> str | None:
        if speaking:
            return "barge" if self.barge_in == "vad" else "barge_wake"
        if self.confirm_id is not None or self.mode == "tap" or time.time() < self.follow_until:
            return "command"
        if self.mode == "handsfree":
            return "wake"
        return None

    def _single_pass(self) -> bool:
        wake = self.app.voice.wake
        return self.oww is None and wake is not None and getattr(wake, "single_pass", False)

    async def _wake_check(self, seg: Segment) -> tuple[bool, str]:
        wake = self.app.voice.wake
        if wake is None:
            return False, ""
        audio = np.concatenate(seg.frames[: int(2.4 * SR / FRAME)])
        return await asyncio.to_thread(wake.check, audio)

    async def _stt(self, audio: np.ndarray) -> str:
        stt = self.app.voice.stt
        if stt is None:
            await self.emit({"type": "notice", "text": "Speech recognition isn't loaded."})
            return ""
        return await asyncio.to_thread(stt.transcribe, audio)

    async def _finish(self, seg: Segment) -> None:
        audio = np.concatenate(seg.frames)
        if seg.kind == "command":
            await self._set_state("thinking")
            text = await self._stt(audio)
            if not text:
                await self._set_state("listening" if self.mode != "off" else "idle")
                return
            await self.handle_utterance(text)
            return
        if self._single_pass():
            # One GPU transcription of the whole utterance; act only if it starts with the wake phrase.
            text = await self._stt(audio)
            matched, cmd = match_wake(text, self.app.cfg.voice.wake_phrases)
            if not matched:
                return
            if seg.kind == "barge_wake":
                await self.interrupt()
            await self._set_state("thinking")
        else:
            if self.oww is not None:
                ok = self._oww_hit >= seg.started - 0.6
            else:
                if seg.wake_task is None:
                    seg.wake_task = self._spawn(self._wake_check(seg))
                ok, _ = await seg.wake_task
            if not ok:
                return
            if seg.kind == "barge_wake":
                await self.interrupt()
            await self._set_state("thinking")
            text = await self._stt(audio)
            matched, cmd = match_wake(text, self.app.cfg.voice.wake_phrases)
            if not matched:
                cmd = text  # the wake model heard it; trust that over the main transcript
        if not cmd.strip(" .,!?"):
            await self.acknowledge()
            return
        await self.handle_utterance(cmd)

    async def acknowledge(self) -> None:
        await self.emit({"type": "user_text", "text": "Hey Max"})
        self._say("Yes?")
        await self.tts_q.join()
        await self._wait_playback()
        self.follow_until = time.time() + self.app.cfg.voice.follow_up_s + 2
        await self._set_state("listening")

    async def handle_utterance(self, text: str) -> None:
        if self.confirm_id and self.app.has_confirm(self.confirm_id):
            await self.emit({"type": "user_text", "text": text})
            ans = parse_confirmation(text, strict=True)
            self.app.resolve_confirm(self.confirm_id, bool(ans))
            return
        if text.lower().strip(" .,!?") in STOP_WORDS:
            await self.interrupt()
            await self._set_state("listening" if self.mode != "off" else "idle")
            return
        if self.turn_active():
            await self.interrupt()
        await self.ensure_conversation("voice")
        await self.emit({"type": "user_text", "text": text})
        self.turn = self._spawn(self._turn(text, channel="voice", speak=self.can_speak()))

    async def interrupt(self) -> None:
        """Stop speaking now; cancel the running turn unless it's waiting for a confirmation."""
        self._gen += 1
        while not self.tts_q.empty():
            try:
                self.tts_q.get_nowait()
                self.tts_q.task_done()
            except asyncio.QueueEmpty:
                break
        if self.sink is not None:
            await self.sink.stop()
        if self.turn_active() and self.confirm_id is None:
            self.turn.cancel()  # type: ignore[union-attr]
        await self._set_state("listening" if self.mode != "off" else "idle")

    # ---- the turn --------------------------------------------------------
    async def _turn(self, text: str, channel: str, speak: bool) -> None:
        conv = await self.ensure_conversation(channel)
        await self._set_state("thinking")
        chunker = SpeechChunker()

        async def on_event(ev: dict[str, Any]) -> None:
            await self.emit(ev)
            if not speak:
                return
            if ev["type"] == "delta":
                for s in chunker.feed(ev["text"]):
                    self._say(s)
            elif ev["type"] == "notice" and ev.get("speak"):
                self._say(ev["text"])

        async def confirm(tool: "Tool", args: dict[str, Any], summary: str) -> bool:
            return await self.ask_confirm(tool, summary, speak)

        turn = Turn(text=text, conv_id=conv, device=self.device, platform=self.platform, channel=channel,
                    from_local_mic=self.local and channel == "voice")
        try:
            await self.app.agent.run(turn, on_event, confirm, session=self)
            if speak:
                for s in chunker.flush():
                    self._say(s)
                await self.tts_q.join()
                await self._wait_playback()
            if channel == "voice":
                self.follow_until = time.time() + self.app.cfg.voice.follow_up_s
            await self._set_state("listening" if self.mode != "off" else "idle")
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.exception("turn failed")
            await self.emit({"type": "error", "text": f"Something went wrong: {e}"})
            if speak:
                self._say("Sorry, something went wrong.")
            await self._set_state("idle")

    async def _wait_playback(self) -> None:
        while self._busy():
            await asyncio.sleep(0.05)

    async def ask_confirm(self, tool: "Tool", summary: str, speak: bool) -> bool:
        cid = uuid.uuid4().hex[:8]
        fut = self.app.register_confirm(cid)
        self.confirm_id = cid
        await self.emit({"type": "confirm_request", "id": cid, "tool": tool.name, "summary": summary})
        if speak:
            self._say(f"I need your confirmation to {summary[0].lower() + summary[1:]}. Say yes, confirm, or no.")
        try:
            ok = await asyncio.wait_for(fut, self.app.cfg.tools.confirm_timeout_s)
        except asyncio.TimeoutError:
            ok = False
        finally:
            self.confirm_id = None
            self.app.cancel_confirm(cid)
        await self.emit({"type": "confirm_resolved", "id": cid, "approved": ok})
        return ok

    # ---- speech output ---------------------------------------------------
    def _say(self, text: str) -> None:
        if self.can_speak() and text.strip():
            self.tts_q.put_nowait((self._gen, text))

    async def announce(self, text: str) -> None:
        """Out-of-turn message (e.g. an image finished)."""
        await self.emit({"type": "notice", "text": text})
        if self.can_speak() and (self.mode != "off" or self.local or self.speak_text_replies):
            self._say(text)

    async def _speaker_loop(self) -> None:
        while True:
            gen, text = await self.tts_q.get()
            try:
                tts = self.app.voice.tts
                if gen != self._gen or tts is None or self.sink is None:
                    continue
                pcm = await asyncio.to_thread(tts.synth, text)
                if gen != self._gen or pcm.size == 0:
                    continue
                await self._set_state("speaking")
                await self.sink.play(pcm)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("tts failed: %s", e)
            finally:
                self.tts_q.task_done()


def _log_task_error(t: asyncio.Task) -> None:
    if not t.cancelled() and t.exception() is not None:
        log.error("background task failed", exc_info=t.exception())
