"""`max bench-images`: time every image preset and provider on THIS machine, and test the fallback.

    .venv\\Scripts\\max bench-images                 # all presets locally (cold + warm) + each cloud provider
    .venv\\Scripts\\max bench-images --fallback      # also kill ComfyUI mid-image and check Auto falls back
    .venv\\Scripts\\max bench-images --presets fast --no-cloud

Writes D:\\MAX\\logs\\bench_images.json and sample images to D:\\MAX\\media\\bench\\. Stop MAX first for clean
numbers (it shares the GPU), or run it while MAX is idle.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import subprocess
import time
from pathlib import Path

from core.config import get_config
from core.hardware import NO_WINDOW, disk_free_gb, probe
from gen.comfy import Comfy
from gen.providers.huggingface import HuggingFaceProvider
from gen.providers.local import LocalComfyProvider
from gen.providers.pollinations import PollinationsProvider
from gen.service import ImageService
from gen.types import GenRequest, ProviderError


def hardware_report(comfy_python: Path) -> dict:
    hw = probe()
    rep: dict = {"cpu": hw.cpu, "ram_gb": hw.ram_gb, "gpus": [g.__dict__ for g in hw.gpus]}
    smi = shutil.which("nvidia-smi")
    if smi:
        try:
            out = subprocess.run([smi], capture_output=True, text=True, timeout=10, creationflags=NO_WINDOW).stdout
            line = next((ln for ln in out.splitlines() if "CUDA Version" in ln), "")
            rep["driver_cuda"] = " ".join(line.replace("|", " ").split())
        except (OSError, subprocess.TimeoutExpired):
            pass
    if comfy_python.exists():
        try:
            rep["torch"] = subprocess.run(
                [str(comfy_python), "-c", "import torch;print(torch.__version__, 'cuda', torch.version.cuda, "
                 "torch.cuda.is_available() and torch.cuda.get_device_name(0))"],
                capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            pass
    return rep


def _kill_comfy(comfy: Comfy) -> str:
    if comfy.proc is not None and comfy.proc.poll() is None:
        comfy.proc.kill()
        return "killed ComfyUI started by the benchmark"
    try:
        import psutil

        port = int(comfy.url.rsplit(":", 1)[1])
        for c in psutil.net_connections(kind="tcp"):
            if c.laddr and c.laddr.port == port and c.status == psutil.CONN_LISTEN and c.pid:
                psutil.Process(c.pid).kill()
                return f"killed ComfyUI pid {c.pid}"
    except Exception as e:  # noqa: BLE001
        return f"couldn't kill ComfyUI: {e}"
    return "ComfyUI wasn't running"


async def _main(args: argparse.Namespace) -> int:
    cfg = get_config()
    cfg.ensure_dirs()
    prof = cfg.active_profile()
    ic = cfg.images
    out_dir = cfg.media_dir / "bench"
    out_dir.mkdir(parents=True, exist_ok=True)
    comfy = Comfy(ic.comfy_url, cfg.comfy_dir, ic.comfy_args, cfg.logs_dir, 60)
    from llm.ollama import OllamaClient

    ollama = OllamaClient(cfg.llm.ollama_url, 30)

    async def free_vram() -> None:
        try:
            await ollama.unload_all()
        except Exception:  # noqa: BLE001 - Ollama not running is fine
            pass
    local = LocalComfyProvider(comfy, ic, prof, cfg.comfy_dir, before_gpu=free_vram)
    clouds = [PollinationsProvider(ic.pollinations), HuggingFaceProvider(ic.huggingface)]
    svc = ImageService([local, *clouds], ic.providers, is_online=lambda: True, cloud_requires_online=False)

    hw = hardware_report(cfg.comfy_dir / ".venv" / "Scripts" / "python.exe")
    print(f"Profile {prof.name} | {hw.get('gpus')} | RAM {hw.get('ram_gb')} GB | disk free "
          f"{disk_free_gb(str(cfg.comfy_dir))} GB\n{hw.get('driver_cuda', 'nvidia-smi not found')}\n"
          f"ComfyUI torch: {hw.get('torch', '?')}\n")
    results: list[dict] = []

    async def show(frac: float, stage: str) -> None:
        print(f"\r    {int(frac * 100):3d}%  {stage[:60]:<60}", end="", flush=True)

    async def one(label: str, provider, req: GenRequest) -> dict:  # noqa: ANN001
        t0 = time.time()
        row = {"test": label, "provider": provider.name, "preset": req.preset}
        try:
            r = await provider.generate(req, show)
            row.update(ok=True, seconds=round(time.time() - t0, 1), model=r.model, size=f"{r.width}x{r.height}",
                       steps=r.steps)
            (out_dir / f"{label.replace(' ', '_')}.png").write_bytes(r.image)
        except ProviderError as e:
            row.update(ok=False, seconds=round(time.time() - t0, 1), error=f"{e.kind}: {e.message}")
        print(f"\r  {label:<28} {'OK ' if row['ok'] else 'ERR'} {row['seconds']:>6.1f}s  "
              f"{row.get('model') or row.get('error', '')}"[:150] + " " * 20)
        results.append(row)
        return row

    presets = [p.strip() for p in args.presets.split(",") if p.strip()]
    if not args.no_local:
        print("Local (ComfyUI on this laptop): first run includes ComfyUI start + model load")
        for preset in presets:
            try:
                native = local.native_size(local.model_for(preset)[1])
            except ProviderError as e:
                print(f"  {preset}: {e.message}")
                continue
            for run in ("cold", "warm"):
                await one(f"local {preset} {run}", local,
                          GenRequest(args.prompt, width=native, height=native, seed=42, preset=preset))
            await comfy.free()  # next preset loads its own model, like a real first use
    if not args.no_cloud:
        print("\nCloud providers")
        for p in clouds:
            ok, why = p.configured()
            if not ok:
                print(f"  {p.name:<28} skipped: {why}")
                continue
            await one(f"{p.name} fast", p, GenRequest(args.prompt, width=1024, height=1024, seed=42))
    if args.fallback:
        print("\nFallback test: start a local image, stop ComfyUI halfway, expect Auto to use the next provider")
        await comfy.ensure_running(timeout=ic.local.start_timeout_s)
        t0 = time.time()
        task = asyncio.create_task(svc.generate(GenRequest(args.prompt, width=512, height=512, seed=7, preset="fast"),
                                                "auto", show))
        while time.time() - t0 < 120 and not task.done():
            await asyncio.sleep(0.5)
            if time.time() - t0 > 4:
                break
        note = _kill_comfy(comfy)
        row = {"test": "fallback", "action": note}
        try:
            r = await task
            row.update(ok=r.provider != "local", provider=r.provider, attempts=r.extra.get("attempts"),
                       seconds=round(time.time() - t0, 1))
            print(f"\r  {note}; image made by {r.provider} after: {r.extra.get('attempts')}" + " " * 20)
        except ProviderError as e:
            clouds_ready = any(p.configured()[0] for p in clouds)
            row.update(ok=not clouds_ready, error=e.message)
            print(f"\r  {note}; clean error (no cloud key configured = expected): {e.message}" + " " * 10)
        results.append(row)
    comfy.stop()
    await comfy.http.aclose()
    await ollama.close()
    for p in clouds:
        await p.close()
    report = {"when": time.strftime("%Y-%m-%d %H:%M"), "profile": prof.name, "hardware": hw, "results": results}
    path = cfg.logs_dir / "bench_images.json"
    path.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"\nSaved {path} and sample images in {out_dir}")
    return 0 if all(r.get("ok", True) for r in results) else 1


def run(args: argparse.Namespace) -> int:
    return asyncio.run(_main(args))
