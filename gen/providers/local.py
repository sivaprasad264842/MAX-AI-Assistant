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

_FRIENDLY = {
    "oom": "ran out of GPU memory (try Fast, a smaller shape or 1 image, or close other GPU apps)",
    "crashed": "ComfyUI crashed, usually out of memory (see logs/comfyui.log)",
    "timeout": "was too slow (images.local.generate_timeout_s)",
}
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
        if override and override not in self.cfg.models:  # a cloud model name passed through "model"
            key = self.profile.image_presets.get(preset_name) or self.preset(preset_name).model or self.profile.image
        m = self.cfg.models.get(key)
        if m is None:
            raise ProviderError(self.name, "not_configured", f"image model '{key}' is not in config.yaml images.models")
        return key, m

    # where ComfyUI looks for each kind of file
    FOLDERS = {"checkpoints": ("checkpoints",), "unet": ("diffusion_models", "unet"),
               "clip": ("text_encoders", "clip"), "vae": ("vae",), "loras": ("loras",),
               "upscale": ("upscale_models",)}

    def find_file(self, kind: str, name: str) -> Path | None:
        for folder in self.FOLDERS[kind]:
            p = self.comfy_dir / "models" / folder / name
            if p.exists():
                return p
        return None

    def checkpoint_path(self, m: ImageModel) -> Path:
        return self.comfy_dir / "models" / "checkpoints" / m.file

    def missing_files(self, m: ImageModel) -> list[str]:
        miss = []
        if m.is_checkpoint:
            if not self.find_file("checkpoints", m.file):
                miss.append(m.file)
        else:
            for kind, name in (("unet", m.file), ("clip", m.clip), ("vae", m.vae)):
                if not name or not self.find_file(kind, name):
                    miss.append(name or f"<{kind} not set in config>")
        return miss

    def gguf_installed(self) -> bool:
        return (self.comfy_dir / "custom_nodes" / "ComfyUI-GGUF").exists()

    def native_size(self, m: ImageModel) -> int:
        return m.native or self.profile.image_size

    def configured(self) -> tuple[bool, str]:
        if not self.comfy.installed():
            return False, f"local: ComfyUI is not installed at {self.comfy_dir} (run setup\\install.ps1)"
        return True, ""

    def checkpoint_model_for(self, preset_name: str) -> tuple[str, ImageModel]:
        """Edits and HD need a classic checkpoint (img2img/upscale templates)."""
        if self.profile.image_edit and self.profile.image_edit in self.cfg.models:
            return self.profile.image_edit, self.cfg.models[self.profile.image_edit]
        for name in (preset_name, "fast", "quality", "photoreal"):
            key, m = self.model_for(name)
            if m.is_checkpoint:
                return key, m
        key = self.profile.image
        m = self.cfg.models.get(key)
        if m is not None and m.is_checkpoint:
            return key, m
        raise ProviderError(self.name, "not_configured", "edits/HD need an SD1.5/SDXL checkpoint model in a preset")

    # ---- generation -----------------------------------------------------
    def build_workflow(self, req: GenRequest, image_name: str = "") -> tuple[dict, str, ImageModel, int]:
        preset_name = "hd" if req.upscale else req.preset
        preset = self.preset(req.preset)
        if req.upscale or req.source_image:
            key, m = self.checkpoint_model_for(req.preset)
        else:
            key, m = self.model_for(req.preset, req.model)
        missing = self.missing_files(m)
        if missing:
            raise ProviderError(self.name, "not_configured",
                                f"model '{key}' is missing {', '.join(missing)} (run: max download --images --model {key})")
        if m.needs_gguf and not self.gguf_installed():
            raise ProviderError(self.name, "not_configured",
                                f"model '{key}' is a GGUF file: install the ComfyUI-GGUF node (setup\\install.ps1)")
        if m.is_checkpoint:
            steps = req.steps or preset.steps or m.steps or self.cfg.steps
        else:
            steps = req.steps or m.steps or self.cfg.steps
        step16 = 16 if m.arch in ("flux2", "flux2_dev", "zimage", "qwen_image") else 8
        lora_ok = bool(m.lora and self.find_file("loras", m.lora))
        v: dict = {
            "ckpt": m.file, "prompt": req.prompt, "negative": req.negative_prompt,
            "width": snap(req.width, step16, 64), "height": snap(req.height, step16, 64), "seed": req.seed,
            "steps": steps, "cfg": preset.cfg if (preset.cfg is not None and m.is_checkpoint) else m.cfg,
            "sampler": m.sampler, "scheduler": m.scheduler,
            "lora": m.lora if lora_ok else "", "lora_strength": m.lora_strength, "clip_skip": m.clip_skip,
            "prefix": f"max_{preset_name}", "hires_scale": preset.hires_scale,
            "hires_steps": preset.hires_steps or max(4, steps // 2), "hires_denoise": preset.hires_denoise,
            "image": image_name, "denoise": req.denoise,
            "vae": m.vae if (m.vae and self.find_file("vae", m.vae)) else "",
            "unet_gguf": m.file if m.file.endswith(".gguf") else "", "unet_st": "" if m.file.endswith(".gguf") else m.file,
            "clip_gguf": m.clip if m.clip.endswith(".gguf") else "", "clip_st": "" if m.clip.endswith(".gguf") else m.clip,
            "clip_type": m.clip_type, "shift": m.shift, "guidance": m.guidance,
        }
        if m.lora and not lora_ok:
            log.warning("LoRA %s not found in ComfyUI/models/loras; generating without it", m.lora)
        if req.upscale:
            up = self.cfg.upscale_model
            v["upscale_model"] = up if up and self.find_file("upscale", up) else ""
            v["denoise"] = self.cfg.upscale_denoise
            v["steps"] = max(steps, int(round(2 / max(v["denoise"], 0.2))))
            wf = templates.build("upscale", v)
        elif req.source_image:
            # few-step models need steps * denoise >= ~1..2 to change anything
            v["steps"] = max(steps, int(round(2 / max(req.denoise, 0.2))))
            wf = templates.build("img2img", v)
        else:
            workflow = m.workflow or (preset.workflow if m.is_checkpoint else m.arch)
            wf = templates.build(workflow, v)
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
            kind = _KIND.get(e.kind, "server")
            raise ProviderError(self.name, kind, _FRIENDLY.get(kind, str(e))) from e
        except templates.TemplateError as e:
            raise ProviderError(self.name, "rejected", f"workflow problem: {e}") from e
        from PIL import Image
        import io
        with Image.open(io.BytesIO(images[0])) as im:
            w, h = im.size
        return GenResult(image=images[0], provider=self.name, model=m.file, seed=req.seed, width=w, height=h,
                         steps=steps, seconds=round(time.time() - t0, 1), extra={"model_key": key})
