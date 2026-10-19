"""ComfyUI API-format workflows (built in code so parameters are always valid).

Only core nodes that have been stable for years are used (checkpoint loader, CLIP encode,
empty latent, KSampler, VAE encode/decode, load/save image)."""
from __future__ import annotations

from pathlib import Path
from typing import Any


def prepare_source(src: Path, dest: Path, max_side: int) -> Path:
    """Resize an image for img2img: long side <= max_side, both sides multiples of 64, RGB PNG."""
    from PIL import Image

    with Image.open(src) as im:
        im = im.convert("RGB")
        scale = min(1.0, max_side / max(im.size))
        w = max(256, int(im.width * scale) // 64 * 64)
        h = max(256, int(im.height * scale) // 64 * 64)
        im.resize((w, h), Image.LANCZOS).save(dest)
    return dest


def _size(v: int | None, default: int) -> int:
    v = int(v or default)
    v = max(256, min(1024, v))
    return v - v % 64


def txt2img(ckpt: str, prompt: str, *, negative: str = "", width: int | None = None, height: int | None = None,
            steps: int = 4, cfg: float = 1.0, sampler: str = "euler_ancestral", scheduler: str = "sgm_uniform",
            seed: int = 0, default_size: int = 512, prefix: str = "max") -> dict[str, Any]:
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["1", 1]}},
        "4": {"class_type": "EmptyLatentImage",
              "inputs": {"width": _size(width, default_size), "height": _size(height, default_size), "batch_size": 1}},
        "5": {"class_type": "KSampler", "inputs": {
            "model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["4", 0],
            "seed": seed, "steps": steps, "cfg": cfg, "sampler_name": sampler, "scheduler": scheduler, "denoise": 1.0}},
        "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "7": {"class_type": "SaveImage", "inputs": {"images": ["6", 0], "filename_prefix": prefix}},
    }


def img2img(ckpt: str, image_name: str, prompt: str, *, denoise: float = 0.6, negative: str = "", steps: int = 4,
            cfg: float = 1.0, sampler: str = "euler_ancestral", scheduler: str = "sgm_uniform", seed: int = 0,
            prefix: str = "max_edit") -> dict[str, Any]:
    """The source image must already be resized (see prepare_source) - no resize node, so this works
    across ComfyUI versions."""
    # Turbo models need enough total steps so that steps * denoise >= 1.
    steps = max(steps, int(round(2 / max(denoise, 0.2))))
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["1", 1]}},
        "4": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "9": {"class_type": "VAEEncode", "inputs": {"pixels": ["4", 0], "vae": ["1", 2]}},
        "5": {"class_type": "KSampler", "inputs": {
            "model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["9", 0],
            "seed": seed, "steps": steps, "cfg": cfg, "sampler_name": sampler, "scheduler": scheduler,
            "denoise": denoise}},
        "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "7": {"class_type": "SaveImage", "inputs": {"images": ["6", 0], "filename_prefix": prefix}},
    }
