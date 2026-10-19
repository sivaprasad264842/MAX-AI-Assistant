"""LOCAL provider: ComfyUI on this laptop (free, private, unlimited)."""
from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Awaitable, Callable

from core.config import ImageModel, ImagePreset, ImagesCfg, Profile
from gen import templates
from gen.comfy import Comfy, ComfyError
from gen.providers.base import snap
from gen.types import GenRequest, GenResult, ProgressFn, ProviderError

log = logging.getLogger("max.img.local")

_KIND = {"not_installed": "not_configured", "start_failed": "unavailable", "crashed": "crashed", "oom": "oom",
         "timeout": "timeout", "rejected": "rejected", "server": "server", "cancelled": "cancelled"}


class LocalComfyProvider:
    name = "local"
    is_local = True

    def __init__(self, comfy: Comfy, images: ImagesCfg, profile: Profile, comfy_dir: Path,
                 before_gpu: Callable[[], Awaitable[object]] | None = None, uploads_dir: Path | None = None) -> None:
        self.comfy = comfy
        self.cfg = images
        self.profile = profile
        self.comfy_dir = comfy_dir
        self.before_gpu = before_gpu     # e.g. unload the LLM from VRAM
        self.uploads_dir = uploads_dir or comfy_dir / "input"

    # ---- model / preset resolution --------------------------------------
    def preset(self, name: str) -> ImagePreset:
        return self.cfg.presets.get(name) or self.cfg.presets.get("fast") or ImagePreset()

    def model_for(self, preset_name: str, override: str | None = None) -> tuple[str, ImageModel]:
        key = override or self.profile.image_presets.get(preset_name) or self.preset(preset_name).model \
            or self.profile.image
        m = self.cfg.models.get(key)
        if m is None:
            raise ProviderError(self.name, "not_configured", f"image model '{key}' is not in config.yaml images.models")
        return key, m

    def checkpoint_path(self, m: ImageModel) -> Path:
        return self.comfy_dir / "models" / "checkpoints" / m.file

    def native_size(self, m: ImageModel) -> int:
        return m.native or self.profile.image_size

    def configured(self) -> tuple[bool, str]:
        if not self.comfy.installed():
            return False, f"local: ComfyUI is not installed at {self.comfy_dir} (run setup\\install.ps1)"
        return True, ""

    # ---- generation -----------------------------------------------------
    def build_workflow(self, req: GenRequest, image_name: str = "") -> tuple[dict, str, ImageModel, int]:
        preset_name = "hd" if req.upscale else req.preset
        preset = self.preset(req.preset)
        key, m = self.model_for(req.preset, req.model)
        if not self.checkpoint_path(m).exists():
            raise ProviderError(self.name, "not_configured",
                                f"checkpoint {m.file} for '{key}' is missing (run: max download --images)")
        steps = req.steps or preset.steps or m.steps or self.cfg.steps
        v: dict = {
            "ckpt": m.file, "prompt": req.prompt, "negative": req.negative_prompt,
            "width": snap(req.width, 8, 64), "height": snap(req.height, 8, 64), "seed": req.seed, "steps": steps,
            "cfg": preset.cfg if preset.cfg is not None else m.cfg, "sampler": m.sampler, "scheduler": m.scheduler,
            "lora": m.lora if m.lora and (self.comfy_dir / "models" / "loras" / m.lora).exists() else "",
            "lora_strength": m.lora_strength, "clip_skip": m.clip_skip, "prefix": f"max_{preset_name}",
            "hires_scale": preset.hires_scale, "hires_steps": preset.hires_steps or max(4, steps // 2),
            "hires_denoise": preset.hires_denoise, "image": image_name, "denoise": req.denoise,
        }
        if m.lora and not v["lora"]:
            log.warning("LoRA %s not found in ComfyUI/models/loras; generating without it", m.lora)
        if req.upscale:
            up = self.cfg.upscale_model
            v["upscale_model"] = up if up and (self.comfy_dir / "models" / "upscale_models" / up).exists() else ""
            v["denoise"] = self.cfg.upscale_denoise
            v["steps"] = max(steps, int(round(2 / max(v["denoise"], 0.2))))
            wf = templates.build("upscale", v)
        elif req.source_image:
            # few-step models need steps * denoise >= ~1..2 to change anything
            v["steps"] = max(steps, int(round(2 / max(req.denoise, 0.2))))
            wf = templates.build("img2img", v)
        else:
            wf = templates.build(preset.workflow, v)
        return wf, key, m, v["steps"]

    async def generate(self, req: GenRequest, progress: ProgressFn) -> GenResult:
        t0 = time.time()
        try:
            image_name = ""
            wf, key, m, steps = self.build_workflow(req, "pending.png" if (req.source_image or req.upscale) else "")
            if self.before_gpu is not None:
                try:
                    await self.before_gpu()
                except Exception as e:  # noqa: BLE001 - freeing VRAM is best-effort
                    log.warning("couldn't free VRAM before image job: %s", e)
            await progress(0.0, "starting image engine")
            try:
                await asyncio.wait_for(self.comfy.ensure_running(timeout=self.cfg.local.start_timeout_s),
                                       timeout=self.cfg.local.start_timeout_s + 5)
            except asyncio.TimeoutError as e:
                raise ComfyError("ComfyUI did not start in time", "start_failed") from e
            if req.source_image or req.upscale:
                image_name = await self.comfy.upload(Path(req.source_image))
                for n in wf.values():
                    if n["class_type"] == "LoadImage":
                        n["inputs"]["image"] = image_name
            images = await self.comfy.execute(wf, progress, timeout=self.cfg.local.generate_timeout_s)
        except ComfyError as e:
            raise ProviderError(self.name, _KIND.get(e.kind, "server"), str(e)) from e
        except templates.TemplateError as e:
            raise ProviderError(self.name, "rejected", f"workflow problem: {e}") from e
        finally:
            await self.comfy.free()
        from PIL import Image
        import io
        with Image.open(io.BytesIO(images[0])) as im:
            w, h = im.size
        return GenResult(image=images[0], provider=self.name, model=m.file, seed=req.seed, width=w, height=h,
                         steps=steps, seconds=round(time.time() - t0, 1), extra={"model_key": key})
