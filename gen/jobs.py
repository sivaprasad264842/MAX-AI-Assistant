"""Background image job queue. One job at a time; the LLM is unloaded from VRAM while it runs."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
import sys
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from gen import workflows
from gen.comfy import ComfyError

if TYPE_CHECKING:
    from core.app import Max
    from tools.registry import ToolContext

log = logging.getLogger("max.jobs")
NEGATIVE = "blurry, low quality, deformed, watermark, text artifacts"


@dataclass
class Job:
    id: str
    kind: str
    prompt: str
    device: str
    status: str = "queued"          # queued | running | done | error
    created: float = field(default_factory=time.time)
    finished: float = 0.0
    file: str = ""
    error: str = ""
    ahead: int = 0
    width: int | None = None
    height: int | None = None
    source: str = ""
    denoise: float = 1.0
    from_local_mic: bool = False

    def public(self) -> dict[str, Any]:
        d = asdict(self)
        d["url"] = f"/media/images/{self.file}" if self.file else ""
        return d


def _fit(width: int | None, height: int | None, limit: int) -> tuple[int, int]:
    """Keep the requested aspect ratio within the model's native pixel budget (limit x limit).
    Few-step models duplicate subjects above their training resolution, and small GPUs get slow."""
    w, h = max(64, width or limit), max(64, height or limit)
    scale = min(1.0, (limit * limit / (w * h)) ** 0.5)
    cap = int(limit * 1.5)  # no extreme strips
    snap = lambda v: max(256, min(cap, int(v * scale)) // 64 * 64)  # noqa: E731
    return snap(w), snap(h)


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:40] or "image"


class JobQueue:
    def __init__(self, app: "Max") -> None:
        self.app = app
        self.q: asyncio.Queue[Job] = asyncio.Queue()
        self.jobs: dict[str, Job] = {}
        self.images_dir = app.cfg.media_dir / "images"
        self.images_dir.mkdir(parents=True, exist_ok=True)
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._worker(), name="image-jobs")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None

    def pending(self) -> int:
        return sum(1 for j in self.jobs.values() if j.status in ("queued", "running"))

    async def submit_image(self, prompt: str, ctx: "ToolContext", width: int | None = None, height: int | None = None,
                           source: Path | None = None, denoise: float = 1.0) -> Job:
        job = Job(id=uuid.uuid4().hex[:6], kind="edit" if source else "image", prompt=prompt.strip(),
                  device=ctx.device, width=width, height=height, source=str(source or ""), denoise=denoise,
                  from_local_mic=ctx.from_local_mic, ahead=self.pending())
        self.jobs[job.id] = job
        await self.q.put(job)
        await self.app.hub.broadcast({"type": "job", "job": job.public()})
        return job

    # ---- gallery ---------------------------------------------------------
    def list_images(self, limit: int = 200) -> list[dict[str, Any]]:
        files = sorted(self.images_dir.glob("*.png"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
        out = []
        for p in files:
            meta: dict[str, Any] = {}
            side = p.with_suffix(".json")
            if side.exists():
                try:
                    meta = json.loads(side.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    pass
            out.append({"file": p.name, "url": f"/media/images/{p.name}", "prompt": meta.get("prompt", ""),
                        "created": p.stat().st_mtime})
        return out

    def find_image(self, name: str = "") -> Path | None:
        name = (name or "").strip()
        if name:
            p = self.images_dir / Path(name).name
            if p.exists() and p.suffix.lower() == ".png":
                return p
            hits = [x for x in self.images_dir.glob("*.png") if name.lower() in x.name.lower()]
            return max(hits, key=lambda x: x.stat().st_mtime) if hits else None
        files = list(self.images_dir.glob("*.png"))
        return max(files, key=lambda x: x.stat().st_mtime) if files else None

    def delete_image(self, name: str) -> bool:
        p = self.images_dir / Path(name).name
        if not p.exists() or p.suffix.lower() != ".png":
            return False
        p.unlink()
        side = p.with_suffix(".json")
        if side.exists():
            side.unlink()
        return True

    # ---- worker ----------------------------------------------------------
    async def _worker(self) -> None:
        while True:
            job = await self.q.get()
            self.app.comfy.busy += 1
            try:
                await self._run(job)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - report every failure to the user
                log.exception("job %s failed", job.id)
                job.status, job.error = "error", str(e) or type(e).__name__
            finally:
                self.app.comfy.busy -= 1
                self.app.comfy.touch()
            job.finished = time.time()
            await self.app.hub.broadcast({"type": "job", "job": job.public()})
            if job.status == "done":
                msg = "Your edited image is ready." if job.kind == "edit" else "Your image is ready."
            else:
                msg = f"Sorry, the image failed. {job.error[:120]}"
            if self.q.empty():
                # Hand the GPU back to the brain (ComfyUI already freed its models; it exits when idle).
                self.app.schedule_brain_warmup()
            await self.app.announce(job.device, msg)
            if job.status == "done" and job.from_local_mic and self.app.cfg.images.open_on_laptop and sys.platform == "win32":
                try:
                    os.startfile(str(self.images_dir / job.file))  # type: ignore[attr-defined]
                except OSError:
                    pass
            self.q.task_done()

    async def _run(self, job: Job) -> None:
        cfg = self.app.cfg
        prof = self.app.profile
        model = cfg.images.models.get(prof.image)
        if model is None:
            raise ComfyError(f"Image model '{prof.image}' is not configured.")
        ckpt = cfg.comfy_dir / "models" / "checkpoints" / model.file
        if not ckpt.exists():
            raise ComfyError(f"Missing checkpoint {model.file}. Run: max download")
        job.status = "running"
        await self.app.hub.broadcast({"type": "job", "job": job.public()})
        unloaded = await self.app.ollama.unload_all()   # free VRAM for the image model
        if unloaded:
            log.info("unloaded %s for image job", unloaded)
        await self.app.comfy.ensure_running()
        seed = random.randint(1, 2**31 - 1)
        common = dict(steps=model.steps or cfg.images.steps, cfg=model.cfg, sampler=model.sampler,
                      scheduler=model.scheduler, seed=seed)
        if job.source:
            tmp = self.app.cfg.media_dir / "uploads" / f"src_{job.id}.png"
            await asyncio.to_thread(workflows.prepare_source, Path(job.source), tmp, prof.image_size)
            try:
                name = await self.app.comfy.upload(tmp)
            finally:
                tmp.unlink(missing_ok=True)
            wf = workflows.img2img(model.file, name, job.prompt, denoise=job.denoise, negative=NEGATIVE, **common)
        else:
            w, h = _fit(job.width, job.height, prof.image_size)
            wf = workflows.txt2img(model.file, job.prompt, negative=NEGATIVE, width=w, height=h,
                                   default_size=prof.image_size, **common)
        t0 = time.time()
        try:
            images = await self.app.comfy.run(wf)
        finally:
            await self.app.comfy.free()
        fname = f"{time.strftime('%Y%m%d_%H%M%S')}_{_slug(job.prompt)}.png"
        (self.images_dir / fname).write_bytes(images[0])
        (self.images_dir / fname).with_suffix(".json").write_text(json.dumps({
            "prompt": job.prompt, "seed": seed, "model": model.file, "kind": job.kind,
            "source": Path(job.source).name if job.source else "", "seconds": round(time.time() - t0, 1),
        }), encoding="utf-8")
        job.file, job.status = fname, "done"
        log.info("job %s done in %.1fs -> %s", job.id, time.time() - t0, fname)
