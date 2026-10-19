"""Download only the models the active hardware profile needs. Safe to re-run."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import httpx

from core.config import Config, get_config

KOKORO_BASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
VAD_URL = "https://raw.githubusercontent.com/snakers4/silero-vad/master/src/silero_vad/data/silero_vad.onnx"


def _fmt(n: float) -> str:
    return f"{n / 1024**3:.2f} GB" if n > 1024**3 else f"{n / 1024**2:.1f} MB"


def download_file(url: str, dest: Path, label: str | None = None) -> bool:
    """Resumable download to dest. Returns True when dest is complete."""
    label = label or dest.name
    if dest.exists() and dest.stat().st_size > 0:
        print(f"  [ok]   {label} already present")
        return True
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    for attempt in range(1, 6):
        have = part.stat().st_size if part.exists() else 0
        headers = {"Range": f"bytes={have}-"} if have else {}
        try:
            with httpx.stream("GET", url, headers=headers, follow_redirects=True, timeout=60) as r:
                if r.status_code == 416:  # already complete
                    break
                if r.status_code not in (200, 206):
                    print(f"  [err]  {label}: HTTP {r.status_code}")
                    return False
                if r.status_code == 200:
                    have = 0  # server ignored Range
                total = have + int(r.headers.get("content-length", 0))
                mode = "ab" if have else "wb"
                last = 0.0
                with open(part, mode) as f:
                    for chunk in r.iter_bytes(1024 * 1024):
                        f.write(chunk)
                        have += len(chunk)
                        now = time.monotonic()
                        if now - last > 2:
                            last = now
                            pct = f"{100 * have / total:5.1f}%" if total else ""
                            print(f"  [..]   {label} {pct} {_fmt(have)}", flush=True)
                if total and have < total:
                    raise httpx.ReadError("incomplete")
            break
        except (httpx.HTTPError, OSError) as e:
            print(f"  [retry] {label} attempt {attempt}: {e}")
            time.sleep(min(30, 3 * attempt))
    else:
        return False
    part.replace(dest)
    print(f"  [ok]   {label} ({_fmt(dest.stat().st_size)})")
    return True


def ollama_pull(cfg: Config, model: str) -> bool:
    base = cfg.llm.ollama_url
    try:
        tags = httpx.get(f"{base}/api/tags", timeout=10).json().get("models", [])
    except httpx.HTTPError:
        print(f"  [err]  Ollama not reachable at {base}. Start Ollama first.")
        return False
    names = {m["name"] for m in tags} | {m["name"].removesuffix(":latest") for m in tags}
    if model in names:
        print(f"  [ok]   ollama {model} already pulled")
        return True
    print(f"  [..]   ollama pull {model}")
    last = 0.0
    try:
        with httpx.stream("POST", f"{base}/api/pull", json={"model": model}, timeout=None) as r:
            for line in r.iter_lines():
                if not line:
                    continue
                msg = json.loads(line)
                if "error" in msg:
                    print(f"  [err]  {model}: {msg['error']}")
                    return False
                now = time.monotonic()
                if msg.get("total") and now - last > 3:
                    last = now
                    print(f"  [..]   {model} {100 * msg.get('completed', 0) / msg['total']:5.1f}%", flush=True)
                if msg.get("status") == "success":
                    print(f"  [ok]   ollama {model}")
                    return True
    except httpx.HTTPError as e:
        print(f"  [err]  {model}: {e}")
    return False


def whisper_download(cfg: Config, name: str) -> bool:
    dest = cfg.models_dir / "whisper" / name
    if (dest / "model.bin").exists():
        print(f"  [ok]   whisper {name} already present")
        return True
    try:
        from faster_whisper.utils import download_model

        print(f"  [..]   whisper {name}")
        download_model(name, output_dir=str(dest))
        print(f"  [ok]   whisper {name}")
        return True
    except Exception as e:  # noqa: BLE001 - report any hub/network error
        print(f"  [err]  whisper {name}: {e}")
        return False


def run(skip_images: bool = False, skip_ollama: bool = False, image_models: list[str] | None = None,
        images_only: bool = False) -> int:
    cfg = get_config()
    cfg.ensure_dirs()
    prof = cfg.active_profile()
    print(f"Profile: {prof.name}\n")
    ok = True

    if images_only:
        skip_ollama = True
    if not skip_ollama:
        print("Brain / vision / memory models (Ollama)")
        for m in dict.fromkeys([prof.llm, cfg.llm.fallback_model, prof.vision, cfg.llm.embed_model]):
            ok &= ollama_pull(cfg, m)

    if not images_only:
        print("\nSpeech models")
        ok &= whisper_download(cfg, prof.stt.model)
        if prof.stt.cpu_fallback and prof.stt.cpu_fallback != prof.stt.model:
            ok &= whisper_download(cfg, prof.stt.cpu_fallback)
        if cfg.voice.wake_model != prof.stt.model:
            ok &= whisper_download(cfg, cfg.voice.wake_model)
        ok &= download_file(KOKORO_BASE + cfg.voice.tts_model, cfg.models_dir / "kokoro" / cfg.voice.tts_model)
        ok &= download_file(KOKORO_BASE + "voices-v1.0.bin", cfg.models_dir / "kokoro" / "voices-v1.0.bin")
        ok &= download_file(VAD_URL, cfg.models_dir / "vad" / "silero_vad.onnx")

    if not skip_images:
        from core.downloads_images import GGUF_NODE_REPO, needs_gguf, plan

        print("\nImage models (ComfyUI)")
        items, problems = plan(cfg, prof, image_models)
        for msg in problems:
            print(f"  [err]  {msg}")
            ok = False
        for label, url, dest in items:
            ok &= download_file(url, dest, label)
        if needs_gguf(cfg, prof, image_models) and not (cfg.comfy_dir / "custom_nodes" / "ComfyUI-GGUF").exists():
            print(f"  [warn] GGUF models need the ComfyUI-GGUF node: run setup\\install.ps1 (or git clone "
                  f"{GGUF_NODE_REPO} into ComfyUI/custom_nodes)")

    print("\nDone." if ok else "\nSome downloads failed - re-run to resume.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(run(skip_images="--skip-images" in sys.argv))
