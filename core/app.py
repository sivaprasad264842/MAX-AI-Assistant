"""MAX Core: wires config, models, memory, tools, jobs and sessions together."""
from __future__ import annotations

import asyncio
import logging
import shutil
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable

import numpy as np

from core.agent import Agent
from core.auth import DeviceRegistry
from core.config import Config, Profile
from core.state import OFFLINE, ONLINE, State
from gen.comfy import Comfy
from gen.jobs import JobQueue
from gen.providers.huggingface import HuggingFaceProvider
from gen.providers.local import LocalComfyProvider
from gen.providers.pollinations import PollinationsProvider
from gen.service import ImageService
from llm.ollama import OllamaClient, OllamaProvider
from llm.openai_compat import OpenAICompatProvider
from llm.router import Router
from memory.manager import MemoryManager
from memory.store import Store
from tools import build_registry

if TYPE_CHECKING:
    from core.session import Session

log = logging.getLogger("max.app")
LOCAL_DEVICE = "laptop-mic"


class VoiceStack:
    """Speech models, loaded once in a background thread and shared by all sessions."""

    def __init__(self, cfg: Config, profile: Profile) -> None:
        self.cfg = cfg
        self.profile = profile
        self.vad = None
        self.stt = None
        self.wake = None
        self.tts = None
        self.errors: dict[str, str] = {}
        self.ready = asyncio.Event()

    def vad_stream(self):  # noqa: ANN201
        if self.vad is None:
            from voice.vad import EnergyStream

            return EnergyStream()
        return self.vad.stream()

    def load(self) -> None:
        from voice.vad import VADFactory

        m = self.cfg.models_dir
        vc = self.cfg.voice
        self.vad = VADFactory(m / "vad" / "silero_vad.onnx")
        try:
            from voice.stt import STT

            st = self.profile.stt
            self.stt = STT(st.model, m, st.device, st.compute_type, vc.language, cpu_fallback=st.cpu_fallback,
                           cuda_dirs=self.cfg.cuda_lib_dirs)
            if vc.openwakeword_model is None:
                from voice.wake import WhisperWake

                if self.stt.device == "cuda" or vc.wake_model == self.stt.name:
                    # GPU transcription is fast enough to spot the wake phrase in the full transcript: one pass.
                    wake_stt = self.stt
                else:
                    wake_stt = STT(vc.wake_model, m, "cpu", "int8", "en", cpu_threads=2)
                    wake_stt.transcribe(np.zeros(16000, dtype=np.float32) + 1e-4)  # warm up
                self.wake = WhisperWake(wake_stt, vc.wake_phrases, single_pass=wake_stt is self.stt)
        except Exception as e:  # noqa: BLE001
            self.errors["stt"] = str(e)
            log.error("speech recognition unavailable: %s", e)
        try:
            from voice.tts import TTS

            self.tts = TTS(m / "kokoro" / vc.tts_model, m / "kokoro" / "voices-v1.0.bin", vc.tts_voice, vc.tts_speed)
            self.tts.synth("ready")  # first call compiles the graph; do it now, not mid-conversation
        except Exception as e:  # noqa: BLE001
            self.errors["tts"] = str(e)
            log.error("text-to-speech unavailable: %s", e)

    def make_oww(self):  # noqa: ANN201
        path = self.cfg.voice.openwakeword_model
        if not path:
            return None
        try:
            from voice.wake import OWWWake

            return OWWWake(Path(path))
        except Exception as e:  # noqa: BLE001
            self.errors["openwakeword"] = str(e)
            log.error("openWakeWord unavailable (%s); wake word disabled for the laptop mic", e)
            return None


class Hub:
    """Connected remote clients (WebSocket sessions)."""

    def __init__(self) -> None:
        self.clients: set["Session"] = set()

    async def broadcast(self, msg: dict[str, Any]) -> None:
        for s in list(self.clients):
            try:
                await s.emit_raw(msg)
            except Exception:  # noqa: BLE001 - dead socket; it is removed on disconnect
                pass

    def by_device(self, device: str) -> list["Session"]:
        return [s for s in self.clients if s.device == device]


class Max:
    SUMMARY_IDLE_S = 60

    def __init__(self, cfg: Config, *, with_voice: bool = True) -> None:
        cfg.ensure_dirs()
        self.cfg = cfg
        self.with_voice = with_voice
        self.profile = cfg.active_profile()
        self.state = State(cfg.data_dir / "data" / "state.json")
        self.devices = DeviceRegistry(cfg.data_dir / "data" / "devices.json")
        self.store = Store(cfg.db_path)
        self.ollama = OllamaClient(cfg.llm.ollama_url, cfg.llm.request_timeout_s)
        p = self.profile
        self.local_llm = OllamaProvider(self.ollama, p.llm, p.llm_ctx, cfg.llm.keep_alive, num_gpu=p.llm_num_gpu)
        local = [self.local_llm]
        if cfg.llm.fallback_model and cfg.llm.fallback_model != p.llm:
            local.append(OllamaProvider(self.ollama, cfg.llm.fallback_model, min(p.llm_ctx, 8192), cfg.llm.keep_alive))
        self.cloud = [OpenAICompatProvider(pr.name, pr.base_url, pr.api_key, pr.model, pr.extra)
                      for pr in cfg.online.providers]
        self.router = Router(local, self.cloud, cfg.online.policy)
        self.memory = MemoryManager(self.store, self._embed, cfg.memory.recall_k, cfg.memory.recall_min_score,
                                    cfg.memory.recent_messages, cfg.memory.summarize_after)
        self.registry = build_registry(cfg)
        self.agent = Agent(self)
        self.comfy = Comfy(cfg.images.comfy_url, cfg.comfy_dir, cfg.images.comfy_args, cfg.logs_dir,
                           cfg.images.idle_shutdown_min)
        ic = cfg.images
        self.image_providers = [
            LocalComfyProvider(self.comfy, ic, self.profile, cfg.comfy_dir, before_gpu=self._free_vram_for_images),
            PollinationsProvider(ic.pollinations),
            HuggingFaceProvider(ic.huggingface),
        ]
        self.images = ImageService(self.image_providers, ic.providers, is_online=lambda: self.state.mode == ONLINE,
                                   cloud_requires_online=ic.cloud_requires_online, ask=self._safety_ask)
        self.jobs = JobQueue(self)
        self.hub = Hub()
        self.voice = VoiceStack(cfg, self.profile)
        self.local_session: "Session | None" = None
        self._local_mic = None
        self._local_sink = None
        self._confirms: dict[str, asyncio.Future] = {}
        self._bg: set[asyncio.Task] = set()
        self._summary_tasks: dict[str, asyncio.Task] = {}
        self.started = time.time()
        self.last_activity = time.time()

    # ---- lifecycle -------------------------------------------------------
    def images_engine_mode(self) -> str:
        mode = (self.cfg.images.engine or "auto").lower()
        if mode == "auto":
            mode = "keep" if self.profile.min_vram_gb >= 5.5 else "ondemand"
        return mode

    async def _preload_images(self) -> None:
        await asyncio.sleep(20)  # let the brain load first so the first chat answer isn't delayed
        try:
            await self.comfy.ensure_running(timeout=self.cfg.images.local.start_timeout_s)
            log.info("image engine (ComfyUI) started with MAX and kept running")
        except Exception as e:  # noqa: BLE001
            log.warning("image engine didn't start (%s); it will be started on the first image", e)

    async def start(self) -> None:
        await asyncio.to_thread(self.comfy.kill_stale)
        self.jobs.start()
        if self.images_engine_mode() == "keep" and self.comfy.installed():
            self.comfy.idle_s = float("inf")
            self.background(self._preload_images())
        self.background(self.comfy.idle_watch())
        self.background(self._backup_loop())
        self.schedule_brain_warmup()
        if self.with_voice:
            self.background(self._load_voice())
        if sys.platform == "win32":
            from tools.windows.apps import START_APPS

            self.background(asyncio.to_thread(START_APPS.get))  # app list for "open X" (slow first call)
        self.background(self.memory.embed(["warm up"]))       # load the embedding model now, not on first question
        log.info("MAX core started (profile %s, mode %s)", self.profile.name, self.state.mode)

    async def _load_voice(self) -> None:
        await asyncio.to_thread(self.voice.load)
        self.voice.ready.set()
        log.info("voice ready (vad=%s, stt=%s, tts=%s)", self.voice.vad.kind if self.voice.vad else "-",
                 "ok" if self.voice.stt else "missing", "ok" if self.voice.tts else "missing")
        if self.cfg.voice.local_mic:
            await self.start_local_voice()

    async def start_local_voice(self) -> None:
        if self.local_session is not None:
            return
        if self.voice.stt is None:
            log.warning("laptop mic not started: speech recognition unavailable")
            return
        from core.session import Session
        from voice.local_audio import LocalMic, LocalSink

        try:
            self._local_sink = LocalSink(self.cfg.voice.output_device) if self.voice.tts else None
            s = Session(self, device=LOCAL_DEVICE, platform="windows", emit_raw=self.hub.broadcast,
                        sink=self._local_sink, local=True, oww=self.voice.make_oww())
            s.conv_provider = self.voice_conversation
            self.local_session = s
            self._local_mic = LocalMic(s.feed, self.cfg.voice.input_device)
            await self._local_mic.start()
            await s.set_voice_mode("handsfree")
            log.info("listening for 'Hey Max' on the laptop mic")
        except Exception as e:  # noqa: BLE001
            self.voice.errors["laptop_audio"] = str(e)
            log.error("laptop mic/speaker unavailable: %s", e)
            self.local_session = None

    async def stop(self) -> None:
        if self._local_mic is not None:
            await self._local_mic.close()
        if self.local_session is not None:
            await self.local_session.close()
        if self._local_sink is not None:
            self._local_sink.close()
        for s in list(self.hub.clients):
            await s.close()
        await self.jobs.stop()
        for t in list(self._bg):
            t.cancel()
        await self.comfy.close()
        for p in self.image_providers:
            if hasattr(p, "close"):
                await p.close()
        for c in self.cloud:
            await c.close()
        await self.ollama.close()
        self.store.close()

    def background(self, coro: Awaitable[Any]) -> asyncio.Task:
        t = asyncio.ensure_future(coro)
        self._bg.add(t)
        t.add_done_callback(self._bg.discard)
        t.add_done_callback(lambda x: x.cancelled() or x.exception() is None
                            or log.warning("background task failed: %s", x.exception()))
        return t

    async def parse_intents(self, text: str):  # noqa: ANN201
        """Fast deterministic commands (Windows laptop tools). None = let the LLM handle it."""
        if sys.platform != "win32":
            return None
        from core.intents import parse
        from tools.windows.apps import app_exists, window_exists

        try:
            return await asyncio.to_thread(parse, text, app_exists, window_exists)
        except Exception as e:  # noqa: BLE001
            log.warning("intent parse failed: %s", e)
            return None

    # ---- images ----------------------------------------------------------
    async def _free_vram_for_images(self) -> None:
        unloaded = await self.ollama.unload_all()
        if unloaded:
            log.info("unloaded %s for image job", unloaded)

    async def _safety_ask(self, question: str) -> str:
        """Yes/no question for the real-person hard block (local LLM, never the cloud)."""
        return await asyncio.wait_for(self.complete_local(question), timeout=30)

    async def enhance_prompt(self, prompt: str, preset: str = "fast") -> dict[str, str] | None:
        """Expand a short prompt into a detailed one (+ negative) with the local LLM (gen/enhance.py)."""
        from gen.enhance import enhance

        long_encoder = False
        local = self.images.providers.get("local")
        if local is not None and hasattr(local, "model_for"):
            try:
                long_encoder = not local.model_for(preset)[1].is_checkpoint  # T5/Qwen encoders read long prompts
            except Exception:  # noqa: BLE001
                pass
        return await enhance(self.complete_local, prompt, preset, long_encoder=long_encoder)

    # ---- models ----------------------------------------------------------
    async def _embed(self, texts: list[str]):  # noqa: ANN202
        return await self.ollama.embed(self.cfg.llm.embed_model, texts)

    def schedule_brain_warmup(self) -> None:
        """Load the brain AND pre-fill its prompt cache, so the next real request starts in about a second."""
        if self.jobs.pending() == 0:
            self.background(self.ollama.warm(self.local_llm, self.agent.prime_messages(),
                                             self.registry.stable_schemas()))

    # ---- background summaries (only while the user is idle) -------------
    def note_activity(self) -> None:
        self.last_activity = time.time()

    def schedule_summary(self, conv_id: str) -> None:
        if not self.memory.needs_summary(conv_id) or conv_id in self._summary_tasks:
            return

        async def run() -> None:
            try:
                # The GPU serves one request at a time; summarising while the user talks would delay them.
                while time.time() - self.last_activity < self.SUMMARY_IDLE_S:
                    await asyncio.sleep(5)
                await self.memory.summarize(conv_id, self.complete_cached)
            finally:
                self._summary_tasks.pop(conv_id, None)

        self._summary_tasks[conv_id] = self.background(run())

    async def _collect(self, provider: OllamaProvider, messages: list[dict[str, Any]]) -> str:
        out = []
        async for ev in provider.stream(messages, None, 0.3):
            if ev.type == "text":
                out.append(ev.text)
        return "".join(out).strip()

    async def complete_local(self, prompt: str) -> str:
        return await self._collect(self.local_llm, [
            {"role": "system", "content": "You are a precise assistant. Follow the instructions exactly."},
            {"role": "user", "content": prompt}])

    async def complete_cached(self, prompt: str) -> str:
        """Background completion that reuses the chat prompt prefix (system + tools), so it doesn't
        evict the cached prefix the next user turn needs. Tool calls in the reply are ignored."""
        from core.agent import SYSTEM_PROMPT

        out = []
        async for ev in self.local_llm.stream(
                [{"role": "system", "content": SYSTEM_PROMPT},
                 {"role": "user", "content": "[context]\nreply style: chat\n[/context]\n\n" + prompt +
                  "\nReply with the text only. Do not call any tools."}],
                self.registry.stable_schemas(), 0.3):
            if ev.type == "text":
                out.append(ev.text)
        return "".join(out).strip()

    async def vision(self, question: str, image_b64: str) -> str:
        on_cpu = self.profile.vision_on_cpu
        vp = OllamaProvider(self.ollama, self.profile.vision, 4096, "10m" if on_cpu else "2m", name="vision",
                            num_gpu=0 if on_cpu else None)
        if not on_cpu:
            await self.ollama.unload_all()  # one big model in VRAM at a time; the brain reloads afterwards
        try:
            return await self._collect(vp, [{"role": "user", "content": question, "images": [image_b64]}]) or \
                "I couldn't make out anything on the screen."
        except Exception as e:  # noqa: BLE001
            return f"The vision model failed: {e}. Run 'max download' to install {self.profile.vision}."
        finally:
            if not on_cpu:
                self.schedule_brain_warmup()

    # ---- modes & announcements ------------------------------------------
    async def set_mode(self, mode: str, announce: bool = True) -> str:
        mode = mode.lower().strip()
        if mode not in (OFFLINE, ONLINE):
            return "Mode must be offline or online."
        self.state.mode = mode
        await self.hub.broadcast({"type": "mode", "mode": mode})
        if mode == ONLINE:
            if not any(c.api_key for c in self.cloud):
                msg = "Online mode is on, but no API keys are set in the .env file, so I'll keep answering locally."
            else:
                msg = "Online mode. I'll tell you whenever a request leaves this laptop."
        else:
            msg = "Offline mode. Everything stays on this laptop."
        if announce:
            await self.hub.broadcast({"type": "notice", "text": msg})
        return msg

    async def announce(self, device: str, text: str) -> None:
        targets = self.hub.by_device(device)
        if device == LOCAL_DEVICE and self.local_session is not None:
            targets.append(self.local_session)
        if not targets:
            await self.hub.broadcast({"type": "notice", "text": text})
            return
        for s in targets:
            await s.announce(text)
        others = [c for c in self.hub.clients if c not in targets]
        for s in others:
            try:
                await s.emit_raw({"type": "notice", "text": text})
            except Exception:  # noqa: BLE001
                pass

    # ---- confirmations (shared so any screen can approve) ---------------
    def register_confirm(self, cid: str) -> asyncio.Future:
        fut = asyncio.get_running_loop().create_future()
        self._confirms[cid] = fut
        return fut

    def has_confirm(self, cid: str | None) -> bool:
        return bool(cid) and cid in self._confirms and not self._confirms[cid].done()

    def resolve_confirm(self, cid: str, approved: bool) -> bool:
        fut = self._confirms.get(cid)
        if fut is None or fut.done():
            return False
        fut.set_result(bool(approved))
        return True

    def cancel_confirm(self, cid: str | None) -> None:
        if cid and cid in self._confirms:
            fut = self._confirms.pop(cid)
            if not fut.done():
                fut.set_result(False)

    # ---- conversations ---------------------------------------------------
    def voice_conversation(self, device: str = LOCAL_DEVICE) -> str:
        """Rolling voice conversation: a new one starts after a long idle gap."""
        conv = self.store.latest_conversation("voice", device)
        idle = self.cfg.memory.voice_conversation_idle_h * 3600
        if conv and time.time() - conv["updated"] < idle:
            return conv["id"]
        return self.store.create_conversation(title="Voice", channel="voice", device=device)

    # ---- backups ---------------------------------------------------------
    def backup(self) -> Path:
        d = self.cfg.data_dir / "backups"
        dest = d / f"max_{time.strftime('%Y%m%d_%H%M%S')}.db"
        self.store.backup_to(dest)
        try:
            from memory.journal import write_chat_index

            write_chat_index(self.store, self.cfg.data_dir / "memory" / "chat_index.md")
        except OSError as e:
            log.warning("chat index not written: %s", e)
        for extra in ("devices.json", "state.json"):
            src = self.cfg.data_dir / "data" / extra
            if src.exists():
                shutil.copy2(src, d / f"{dest.stem}_{extra}")
        backups = sorted(d.glob("max_*.db"))
        for old in backups[: max(0, len(backups) - self.cfg.memory.backup_keep)]:
            for f in d.glob(f"{old.stem}*"):
                f.unlink(missing_ok=True)
        self.state.set("last_backup", time.time())
        return dest

    async def _backup_loop(self) -> None:
        while True:
            if time.time() - float(self.state.get("last_backup", 0)) > 86400:
                try:
                    p = await asyncio.to_thread(self.backup)
                    log.info("backup written: %s", p)
                except Exception as e:  # noqa: BLE001
                    log.error("backup failed: %s", e)
            await asyncio.sleep(3600)
