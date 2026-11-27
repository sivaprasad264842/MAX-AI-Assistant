"""Background image job queue. One job at a time; the LLM is unloaded from VRAM only when the LOCAL
provider runs. Every image is saved with a JSON sidecar (prompt, seed, model, provider, preset, timing)."""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import re
import sys
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from gen import workflows
from gen.types import ContentBlocked, GenRequest, ProviderError

if TYPE_CHECKING:
    from core.app import Max
    from tools.registry import ToolContext

log = logging.getLogger("max.jobs")
NEGATIVE = "blurry, low quality, deformed, watermark, text artifacts"
ASPECTS = {"1:1": (1, 1), "4:3": (4, 3), "3:4": (3, 4), "3:2": (3, 2), "2:3": (2, 3), "16:9": (16, 9),
           "9:16": (9, 16), "21:9": (21, 9)}
PRESETS = ("fast", "quality", "photoreal")


@dataclass
class Job:
    id: str
    kind: str                       # image | edit | variation | upscale
    prompt: str
    device: str
    status: str = "queued"          # queued | running | done | error | cancelled
    created: float = field(default_factory=time.time)
    finished: float = 0.0
    file: str = ""                  # first image (back-compat)
    files: list[str] = field(default_factory=list)
    error: str = ""
    ahead: int = 0
    width: int | None = None
    height: int | None = None
    aspect: str = ""
    source: str = ""
    denoise: float = 1.0
    from_local_mic: bool = False
    preset: str = "fast"
    provider_choice: str = "auto"
    provider: str = ""              # provider that made the (last) image
    model: str = ""
    seed: int = 0                   # 0 = random
    seeds: list[int] = field(default_factory=list)
    count: int = 1
    negative: str = ""
    enhance: bool = False
    final_prompt: str = ""
    progress: float = 0.0           # 0..1 over the whole batch
    stage: str = ""
    notes: list[str] = field(default_factory=list)

    def public(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("source", None)
        d["source"] = Path(self.source).name if self.source else ""
        d["url"] = f"/media/images/{self.file}" if self.file else ""
        d["urls"] = [f"/media/images/{f}" for f in self.files]
        return d


def _fit(width: int | None, height: int | None, limit: int) -> tuple[int, int]:
    """Keep the requested aspect ratio within the model's native pixel budget (limit x limit).
    Few-step models duplicate subjects above their training resolution, and small GPUs get slow."""
    w, h = max(64, width or limit), max(64, height or limit)
    scale = min(1.0, (limit * limit / (w * h)) ** 0.5)
    cap = int(limit * 1.5)  # no extreme strips
    snap = lambda v: max(256, min(cap, int(v * scale)) // 64 * 64)  # noqa: E731
    return snap(w), snap(h)


def aspect_size(aspect: str, limit: int) -> tuple[int, int]:
    a, b = ASPECTS.get(aspect, (1, 1))
    return _fit(a * 1000, b * 1000, limit)


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:40] or "image"


def _png(data: bytes) -> tuple[bytes, int, int]:
    """Cloud providers return JPEG/WebP; store everything as PNG for one gallery format."""
    from PIL import Image

    with Image.open(io.BytesIO(data)) as im:
        w, h = im.size
        if im.format == "PNG":
            return data, w, h
        out = io.BytesIO()
        im.convert("RGB").save(out, "PNG")
        return out.getvalue(), w, h


class JobQueue:
    def __init__(self, app: "Max") -> None:
        self.app = app
        self.q: asyncio.Queue[Job] = asyncio.Queue()
        self.jobs: dict[str, Job] = {}
        self.images_dir = app.cfg.media_dir / "images"
        self.images_dir.mkdir(parents=True, exist_ok=True)
        self._task: asyncio.Task | None = None
        self._running: tuple[Job, asyncio.Task] | None = None
        self._last_emit = 0.0
        self._meta_cache: dict[str, tuple[int, dict[str, Any]]] = {}  # sidecar path -> (mtime_ns, meta)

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

    # ---- submit -----------------------------------------------------------
    async def submit(self, prompt: str, *, device: str, from_local_mic: bool = False, kind: str = "image",
                     preset: str = "fast", provider: str = "auto", aspect: str = "", width: int | None = None,
                     height: int | None = None, seed: int = 0, count: int = 1, negative: str = "",
                     enhance: bool | None = None, source: Path | None = None, denoise: float = 1.0) -> Job:
        prompt = (prompt or "").strip()
        if not prompt and kind not in ("upscale", "variation"):
            raise ValueError("empty prompt")
        preset = preset if preset in PRESETS else "fast"
        count = max(1, min(int(count or 1), self.app.cfg.images.max_batch))
        job = Job(id=uuid.uuid4().hex[:6], kind=kind, prompt=prompt, device=device, preset=preset,
                  provider_choice=(provider or "auto").lower(), aspect=aspect if aspect in ASPECTS else "",
                  width=width, height=height, seed=max(0, int(seed or 0)), count=count, negative=negative.strip(),
                  enhance=self.app.cfg.images.enhance_default if enhance is None else bool(enhance),
                  source=str(source or ""), denoise=denoise, from_local_mic=from_local_mic, ahead=self.pending())
        self.jobs[job.id] = job
        await self.q.put(job)
        await self._emit(job, force=True)
        return job

    async def submit_image(self, prompt: str, ctx: "ToolContext", width: int | None = None, height: int | None = None,
                           source: Path | None = None, denoise: float = 1.0, **kw: Any) -> Job:
        """Used by the chat/voice tools."""
        return await self.submit(prompt, device=ctx.device, from_local_mic=ctx.from_local_mic,
                                 kind="edit" if source else kw.pop("kind", "image"), width=width, height=height,
                                 source=source, denoise=denoise, **kw)

    def cancel(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if job is None or job.status not in ("queued", "running"):
            return False
        if job.status == "queued":
            job.status, job.stage = "cancelled", "cancelled"
            return True
        if self._running and self._running[0] is job:
            self._running[1].cancel()
            return True
        return False

    # ---- gallery ---------------------------------------------------------
    def meta(self, p: Path) -> dict[str, Any]:
        side = p.with_suffix(".json")
        try:
            key = (str(side), side.stat().st_mtime_ns)
        except OSError:
            return {}
        hit = self._meta_cache.get(key[0])
        if hit is not None and hit[0] == key[1]:
            return hit[1]
        try:
            data = json.loads(side.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        if len(self._meta_cache) > 5000:
            self._meta_cache.clear()
        self._meta_cache[key[0]] = (key[1], data)
        return data

    def list_images(self, limit: int = 200) -> list[dict[str, Any]]:
        stamped = []
        for p in self.images_dir.glob("*.png"):
            try:
                stamped.append((p.stat().st_mtime, p))
            except OSError:  # deleted meanwhile
                continue
        out = []
        for mtime, p in sorted(stamped, key=lambda x: x[0], reverse=True)[:limit]:
            meta = self.meta(p)
            out.append({"file": p.name, "url": f"/media/images/{p.name}", "prompt": meta.get("prompt", ""),
                        "created": mtime, **{k: meta.get(k) for k in (
                            "final_prompt", "negative", "seed", "model", "provider", "preset", "width", "height",
                            "seconds", "kind", "steps")}})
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

    def is_uploaded_photo(self, p: Path) -> bool:
        """True for photos the user uploaded (not made by MAX) - edits of these get the deepfake check."""
        m = self.meta(p)
        return not m.get("provider") and not m.get("seed")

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
    async def _emit(self, job: Job, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_emit < 0.35:
            return
        self._last_emit = now
        await self.app.hub.broadcast({"type": "job", "job": job.public()})

    async def _worker(self) -> None:
        while True:
            job = await self.q.get()
            if job.status == "cancelled":
                await self._emit(job, force=True)
                self.q.task_done()
                continue
            task = asyncio.create_task(self._run(job), name=f"image-job-{job.id}")
            self._running = (job, task)
            self.app.comfy.busy += 1
            try:
                await task
            except asyncio.CancelledError:
                if self._task is not None and self._task.cancelling():
                    raise  # the queue itself is shutting down
                job.status, job.stage = "cancelled", "cancelled"
            except ContentBlocked as e:
                job.status, job.error = "error", str(e)
            except ProviderError as e:
                job.status, job.error = "error", e.message
            except Exception as e:  # noqa: BLE001 - report every failure to the user
                log.exception("job %s failed", job.id)
                job.status, job.error = "error", str(e) or type(e).__name__
            finally:
                self._running = None
                self.app.comfy.busy -= 1
                self.app.comfy.touch()
            job.finished = time.time()
            await self._emit(job, force=True)
            if job.status == "done":
                n = len(job.files)
                what = {"edit": "Your edited image is", "upscale": "The HD version is",
                        "variation": "Your variation is"}.get(job.kind, "Your image is" if n == 1 else f"Your {n} images are")
                msg = f"{what} ready" + (f" (made in the cloud by {job.provider})." if job.provider != "local" else ".")
            elif job.status == "cancelled":
                msg = "Image cancelled."
            else:
                msg = f"Sorry, the image failed. {job.error[:200]}"
            if self.q.empty():
                # Batch/queue done: hand the GPU back to the brain (model stays cached in RAM; ComfyUI exits
                # when idle). Big GPUs keep the image model in VRAM for instant follow-ups.
                keep = cfg_keep if (cfg_keep := self.app.cfg.images.keep_in_vram) is not None \
                    else self.app.profile.min_vram_gb >= 11.5
                if not keep and self.app.comfy.proc is not None:
                    await self.app.comfy.free()
                self.app.schedule_brain_warmup()
            await self.app.announce(job.device, msg)
            if job.status == "done" and job.from_local_mic and self.app.cfg.images.open_on_laptop and sys.platform == "win32":
                try:
                    os.startfile(str(self.images_dir / job.file))  # type: ignore[attr-defined]
                except OSError:
                    pass
            self.q.task_done()

    async def _run(self, job: Job) -> None:
        app, cfg = self.app, self.app.cfg
        svc = app.images
        job.status, job.stage = "running", "preparing"
        await self._emit(job, force=True)
        src = Path(job.source) if job.source else None
        src_meta = self.meta(src) if src else {}
        edit_of_photo = bool(src and job.kind == "edit" and self.is_uploaded_photo(src))

        # Variation / upscale reuse the source image's prompt and settings.
        prompt = job.prompt or src_meta.get("final_prompt") or src_meta.get("prompt", "")
        if job.kind == "variation" and src_meta.get("preset") in PRESETS:
            job.preset = src_meta["preset"]
        if not prompt or prompt == "uploaded photo":
            prompt = "high quality photo, detailed" if job.kind == "upscale" else prompt
        if not prompt:
            raise ProviderError("images", "rejected", "This image has no prompt to vary. Describe what you want.")

        # 1. hard blocks on the user's own words (before any rewrite can hide them)
        await svc.check(prompt, edit_of_photo=edit_of_photo)
        negative = job.negative or ""
        # 2. optional prompt enhancer (Phase 3)
        if job.enhance and job.kind in ("image", "variation"):
            job.stage = "enhancing prompt"
            await self._emit(job, force=True)
            enh = await app.enhance_prompt(prompt, job.preset)
            if enh:
                prompt, negative = enh["prompt"], negative or enh.get("negative", "")
                await svc.check(prompt, edit_of_photo=edit_of_photo)
        job.final_prompt = prompt
        if not negative:
            negative = self._default_negative(job.preset)
        job.negative = negative

        # 3. size
        m = self._local_model(job.preset)
        native = (m.native if m is not None and m.native else None) or app.profile.image_size
        tmp: Path | None = None
        if job.kind == "upscale" and src:
            from PIL import Image

            with Image.open(src) as im:
                w, h = im.width * 2, im.height * 2
            scale = min(1.0, 2048 / max(w, h))
            w, h = int(w * scale) // 8 * 8, int(h * scale) // 8 * 8
        elif src and job.kind == "variation":
            from PIL import Image

            with Image.open(src) as im:
                w, h = _fit(im.width, im.height, native)
        elif src:
            tmp = cfg.media_dir / "uploads" / f"src_{job.id}.png"
            await asyncio.to_thread(workflows.prepare_source, src, tmp, native)
            from PIL import Image

            with Image.open(tmp) as im:
                w, h = im.size
        elif job.aspect:
            w, h = aspect_size(job.aspect, native)
        else:
            w, h = _fit(job.width, job.height, native)

        base_seed = job.seed or int.from_bytes(os.urandom(4), "big") % (2**31 - 2) + 1
        if job.kind == "variation":
            base_seed = int.from_bytes(os.urandom(4), "big") % (2**31 - 2) + 1  # new seed, same prompt
        provider = job.provider_choice
        if job.kind in ("edit", "upscale"):
            provider = "local"  # cloud providers can't read images from this laptop
        try:
            for i in range(job.count):
                seed = base_seed + i
                # edit = img2img on the resized source; upscale = HD pass on the original file;
                # image / variation = text-to-image (a variation is the same prompt with a new seed)
                source_image = str(tmp) if job.kind == "edit" else str(src) if job.kind == "upscale" else ""
                req = GenRequest(prompt=prompt, negative_prompt=negative, width=w, height=h, seed=seed,
                                 preset=job.preset, source_image=source_image,
                                 denoise=job.denoise if job.kind == "edit" else 1.0, upscale=job.kind == "upscale")

                async def progress(frac: float, stage: str, i: int = i) -> None:
                    job.progress = round((i + max(0.0, min(1.0, frac))) / job.count, 3)
                    new_stage = stage if job.count == 1 else f"image {i + 1}/{job.count}: {stage}"
                    changed, job.stage = new_stage != job.stage, new_stage
                    await self._emit(job, force=changed)  # throttle progress ticks, never drop a stage change

                res = await svc.generate(req, provider, progress, edit_of_photo=edit_of_photo, checked=True)
                data, rw, rh = await asyncio.to_thread(_png, res.image)
                fname = f"{time.strftime('%Y%m%d_%H%M%S')}_{_slug(job.prompt or prompt)}" + \
                        (f"_{i + 1}" if job.count > 1 else "") + ("_hd" if job.kind == "upscale" else "") + ".png"
                (self.images_dir / fname).write_bytes(data)
                meta = {
                    "prompt": job.prompt or prompt, "final_prompt": prompt, "negative": negative, "seed": res.seed,
                    "model": res.model, "provider": res.provider, "preset": job.preset, "kind": job.kind,
                    "width": rw, "height": rh, "steps": res.steps, "seconds": res.seconds,
                    "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "enhanced": job.enhance and prompt != job.prompt,
                    "source": src.name if src else "", "attempts": res.extra.get("attempts", []),
                }
                (self.images_dir / fname).with_suffix(".json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
                job.files.append(fname)
                job.file = job.files[0]
                job.seeds.append(res.seed)
                job.provider, job.model = res.provider, res.model
                job.notes = res.extra.get("attempts", [])
                log.info("job %s image %d/%d by %s (%s) in %.1fs -> %s", job.id, i + 1, job.count, res.provider,
                         res.model, res.seconds, fname)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
        job.status, job.stage, job.progress = "done", "done", 1.0

    def _local_model(self, preset: str):  # noqa: ANN202 - ImageModel | None
        local = self.app.images.providers.get("local")
        if local is None or not hasattr(local, "model_for"):
            return None
        try:
            return local.model_for(preset)[1]
        except ProviderError:
            return None

    def _default_negative(self, preset: str) -> str:
        m = self._local_model(preset)
        if m is not None and m.negative is not None:
            return m.negative
        return self.app.cfg.images.default_negative
