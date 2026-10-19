"""Image model downloads: everything the active profile's presets need (+ extra models on request)."""
from __future__ import annotations

from pathlib import Path

from core.config import Config, Profile

GGUF_NODE_REPO = "https://github.com/city96/ComfyUI-GGUF"


def needed_models(cfg: Config, prof: Profile, extra: list[str] | None = None) -> list[str]:
    keys = [prof.image, prof.image_edit, *prof.image_presets.values()]
    keys += [p.model for p in cfg.images.presets.values() if p.model]
    keys += list(extra or [])
    return [k for k in dict.fromkeys(keys) if k]


def plan(cfg: Config, prof: Profile, extra: list[str] | None = None) -> tuple[list[tuple[str, str, Path]], list[str]]:
    """[(label, url, dest)], [problems]."""
    items: list[tuple[str, str, Path]] = []
    problems: list[str] = []
    models_root = cfg.comfy_dir / "models"
    for key in needed_models(cfg, prof, extra):
        m = cfg.images.models.get(key)
        if m is None:
            problems.append(f"image model '{key}' is not in config.yaml images.models")
            continue
        if not m.downloads:
            problems.append(f"{key}: no download URL - place {m.file} in ComfyUI/models yourself")
            continue
        for rel, url in m.downloads.items():
            items.append((f"{key}: {Path(rel).name}", url, models_root / rel))
    up = cfg.images.upscale_model
    if up and cfg.images.upscale_url:
        items.append((f"HD upscaler: {up}", cfg.images.upscale_url, models_root / "upscale_models" / up))
    seen: set[Path] = set()
    unique = []
    for it in items:  # shared files (text encoders, VAEs) only once
        if it[2] not in seen:
            seen.add(it[2])
            unique.append(it)
    return unique, problems


def needs_gguf(cfg: Config, prof: Profile, extra: list[str] | None = None) -> bool:
    return any(cfg.images.models[k].needs_gguf for k in needed_models(cfg, prof, extra) if k in cfg.images.models)
