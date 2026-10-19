"""`max doctor`: check every component and print green / yellow / red with a fix."""
from __future__ import annotations

import importlib
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass

import httpx

from core.config import PROJECT_ROOT, Config
from core.hardware import disk_free_gb, probe

GREEN, YELLOW, RED, DIM, RESET = "\033[32m", "\033[33m", "\033[31m", "\033[2m", "\033[0m"
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


@dataclass
class Check:
    name: str
    status: str   # ok | warn | fail
    detail: str = ""
    fix: str = ""


def _user_env(name: str) -> str:
    """The saved per-user value (what Ollama sees at logon), not this process's possibly stale copy."""
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                return str(winreg.QueryValueEx(k, name)[0])
        except OSError:
            pass
    return os.environ.get(name, "")


def _mark(status: str) -> str:
    return {"ok": f"{GREEN}[ OK ]{RESET}", "warn": f"{YELLOW}[WARN]{RESET}", "fail": f"{RED}[FAIL]{RESET}"}[status]


def run_checks(cfg: Config) -> list[Check]:
    out: list[Check] = []
    add = out.append
    prof = cfg.active_profile()
    hw = probe()

    v = sys.version_info
    add(Check("Python", "ok" if (3, 11) <= v[:2] < (3, 13) else "warn", f"{v.major}.{v.minor}.{v.micro}",
              "Use Python 3.11 or 3.12 (setup\\install.ps1 creates the right venv)."))

    missing = []
    for mod in ("fastapi", "uvicorn", "httpx", "numpy", "onnxruntime", "faster_whisper", "kokoro_onnx",
                "sounddevice", "psutil", "PIL", "send2trash", "yaml"):
        try:
            importlib.import_module(mod)
        except Exception:  # noqa: BLE001
            missing.append(mod)
    if sys.platform == "win32":
        for mod in ("pycaw", "pyautogui", "screen_brightness_control", "comtypes"):
            try:
                importlib.import_module(mod)
            except Exception:  # noqa: BLE001
                missing.append(mod)
    add(Check("Python packages", "fail" if missing else "ok", "missing: " + ", ".join(missing) if missing else "all present",
              "pip install -e .[dev]"))

    if hw.gpus:
        g = hw.gpus[0]
        add(Check("GPU", "ok", f"{g.name}, {g.vram_gb} GB VRAM, driver {g.driver}"))
    else:
        add(Check("GPU", "warn", "no NVIDIA GPU detected - CPU profile", "Install the NVIDIA driver if you have a GPU."))
    add(Check("Profile", "ok", f"{prof.name}: brain {prof.llm}, speech {prof.stt.model}/{prof.stt.device}, images {prof.image}"))

    free = disk_free_gb(str(cfg.data_dir))
    add(Check("Disk space", "ok" if free > 20 else "warn" if free > 5 else "fail", f"{free} GB free at {cfg.data_dir}",
              "Free up space or move paths.data in config.yaml."))
    try:
        cfg.ensure_dirs()
        t = cfg.data_dir / "data" / ".write_test"
        t.write_text("x")
        t.unlink()
        add(Check("Data folder", "ok", str(cfg.data_dir)))
    except OSError as e:
        add(Check("Data folder", "fail", str(e), "Check paths.data in config.yaml."))

    # Ollama
    try:
        r = httpx.get(f"{cfg.llm.ollama_url}/api/version", timeout=3)
        add(Check("Ollama", "ok", f"v{r.json().get('version')} at {cfg.llm.ollama_url}"))
        tags = httpx.get(f"{cfg.llm.ollama_url}/api/tags", timeout=5).json().get("models", [])
        names = {m["name"] for m in tags} | {m["name"].removesuffix(":latest") for m in tags}
        for label, model, required in (("Brain model", prof.llm, True), ("Fallback model", cfg.llm.fallback_model, False),
                                       ("Vision model", prof.vision, False), ("Embedding model", cfg.llm.embed_model, True)):
            ok = model in names
            add(Check(label, "ok" if ok else ("fail" if required else "warn"), model,
                      "" if ok else f"ollama pull {model}   (or: max download)"))
        mdir = _user_env("OLLAMA_MODELS")
        if sys.platform == "win32":
            add(Check("Ollama model folder", "ok" if mdir else "warn", mdir or "default (C: drive)",
                      f"setx OLLAMA_MODELS {cfg.models_dir / 'ollama'} and restart Ollama"))
    except (httpx.HTTPError, ValueError):
        add(Check("Ollama", "fail", "not reachable", "Start Ollama (Start menu > Ollama) or install from ollama.com"))

    # Speech
    m = cfg.models_dir
    wdir = m / "whisper" / prof.stt.model / "model.bin"
    where = "GPU" if prof.stt.device == "cuda" else "CPU"
    add(Check("Speech-to-text", "ok" if wdir.exists() else "fail", f"whisper {prof.stt.model} ({where})", "max download"))
    if prof.stt.device == "cuda":
        from voice.cuda import add_cuda_dirs

        dirs = add_cuda_dirs(cfg.cuda_lib_dirs)
        add(Check("CUDA libraries", "ok" if dirs else "warn", dirs[0] if dirs else "not found - speech falls back to CPU",
                  "Install ComfyUI (setup\\install.ps1) or: pip install nvidia-cublas-cu12 nvidia-cudnn-cu12"))
        if prof.stt.cpu_fallback:
            fb = m / "whisper" / prof.stt.cpu_fallback / "model.bin"
            add(Check("Speech fallback", "ok" if fb.exists() else "warn", f"whisper {prof.stt.cpu_fallback} (CPU)",
                      "max download"))
    if prof.stt.device == "cuda" and not cfg.voice.openwakeword_model:
        add(Check("Wake word", "ok", f"'{cfg.voice.wake_phrases[0]}' checked in the GPU transcript "
                                     f"(CPU fallback: whisper {cfg.voice.wake_model})"))
    elif cfg.voice.wake_model != prof.stt.model and not cfg.voice.openwakeword_model:
        wk = m / "whisper" / cfg.voice.wake_model / "model.bin"
        add(Check("Wake word", "ok" if wk.exists() else "fail", f"whisper {cfg.voice.wake_model} spotting '{cfg.voice.wake_phrases[0]}'",
                  "max download"))
    elif cfg.voice.openwakeword_model:
        p = cfg.voice.openwakeword_model
        add(Check("Wake word", "ok" if os.path.exists(p) else "fail", f"openWakeWord {p}", "Check voice.openwakeword_model"))
    kok = m / "kokoro" / cfg.voice.tts_model
    voices = m / "kokoro" / "voices-v1.0.bin"
    add(Check("Text-to-speech", "ok" if kok.exists() and voices.exists() else "fail",
              f"Kokoro ({cfg.voice.tts_voice})", "max download"))
    vad = m / "vad" / "silero_vad.onnx"
    add(Check("Voice activity", "ok" if vad.exists() else "warn", "Silero VAD" if vad.exists() else "energy fallback",
              "max download"))
    try:
        import sounddevice as sd

        din = sd.query_devices(kind="input")
        dout = sd.query_devices(kind="output")
        add(Check("Microphone", "ok", din["name"]))
        add(Check("Speaker", "ok", dout["name"]))
    except Exception as e:  # noqa: BLE001
        add(Check("Audio devices", "warn", str(e)[:80], "Plug in / enable a mic, or set voice.local_mic: false"))

    # Images
    comfy = cfg.comfy_dir
    py = comfy / ".venv" / "Scripts" / "python.exe"
    add(Check("ComfyUI", "ok" if (comfy / "main.py").exists() and py.exists() else "fail", str(comfy),
              "setup\\install.ps1 (installs ComfyUI + CUDA PyTorch)"))
    from core.downloads_images import needed_models

    for key in needed_models(cfg, prof):
        im = cfg.images.models.get(key)
        if im is None:
            add(Check(f"Image model {key}", "fail", "not in config.yaml images.models", "fix the profile's image_presets"))
            continue
        miss = []
        for rel in im.downloads or {f"checkpoints/{im.file}": ""}:
            if not (comfy / "models" / rel).exists():
                miss.append(rel.split("/")[-1])
        roles = [n for n, k in prof.image_presets.items() if k == key]
        if key == prof.image and not prof.image_presets:
            roles.append("all presets")
        if key == (prof.image_edit or prof.image):
            roles.append("edits/HD")
        used = ", ".join(dict.fromkeys(roles)) or "default"
        add(Check(f"Image model {key}", "fail" if miss else "ok", f"{used}" + (f" - missing {', '.join(miss)}" if miss else ""),
                  f"max download --images --model {key}"))
        if im.needs_gguf and not (comfy / "custom_nodes" / "ComfyUI-GGUF").exists():
            add(Check("ComfyUI-GGUF node", "fail", f"needed by {key}", "setup\\install.ps1"))
    if cfg.images.upscale_model:
        up = comfy / "models" / "upscale_models" / cfg.images.upscale_model
        add(Check("HD upscaler", "ok" if up.exists() else "warn", cfg.images.upscale_model,
                  "" if up.exists() else "max download --images (HD still works with Lanczos without it)"))
    for name, pc in (("Pollinations key", cfg.images.pollinations), ("Hugging Face token", cfg.images.huggingface)):
        add(Check(name, "ok" if pc.api_key else "warn", "set" if pc.api_key else f"no {pc.key_env} (cloud fallback off)",
                  "" if pc.api_key else "optional: add it to .env"))
    try:
        httpx.get(f"{cfg.images.comfy_url}/system_stats", timeout=2)
        add(Check("ComfyUI server", "ok", "running"))
    except httpx.HTTPError:
        add(Check("ComfyUI server", "ok", "stopped (MAX starts it on demand)"))

    # Network / access
    ts = shutil.which("tailscale") or (r"C:\Program Files\Tailscale\tailscale.exe"
                                       if os.path.exists(r"C:\Program Files\Tailscale\tailscale.exe") else None)
    if not ts:
        add(Check("Tailscale", "warn", "not installed (phone/iPad access disabled)", "winget install tailscale.tailscale"))
    else:
        try:
            st = subprocess.run([ts, "status"], capture_output=True, text=True, timeout=8, creationflags=NO_WINDOW)
            up = st.returncode == 0
            add(Check("Tailscale", "ok" if up else "warn", "connected" if up else "installed, not logged in",
                      "" if up else "Open Tailscale and log in"))
            if up:
                sv = subprocess.run([ts, "serve", "status"], capture_output=True, text=True, timeout=8,
                                    creationflags=NO_WINDOW)
                port = str(cfg.server.port)
                ok = port in sv.stdout
                add(Check("Tailscale HTTPS", "ok" if ok else "warn", sv.stdout.strip().splitlines()[0] if ok and sv.stdout.strip() else "not serving MAX",
                          f"tailscale serve --bg {port}"))
        except (OSError, subprocess.TimeoutExpired) as e:
            add(Check("Tailscale", "warn", str(e)))
    if cfg.server.host not in ("127.0.0.1", "localhost", "::1") and not cfg.server.host.startswith("100."):
        add(Check("Server bind", "fail", cfg.server.host, "Set server.host: 127.0.0.1 (never expose MAX publicly)"))
    else:
        add(Check("Server bind", "ok", f"{cfg.server.host}:{cfg.server.port} (private)"))
    try:
        r = httpx.get(f"http://127.0.0.1:{cfg.server.port}/api/health", timeout=2)
        add(Check("MAX server", "ok" if r.status_code == 200 else "warn", "running" if r.status_code == 200 else str(r.status_code)))
    except httpx.HTTPError:
        add(Check("MAX server", "warn", "not running", "max serve   (or enable autostart: setup\\autostart.ps1)"))

    from core.auth import DeviceRegistry

    devs = DeviceRegistry(cfg.data_dir / "data" / "devices.json").list()
    add(Check("Paired devices", "ok" if devs else "warn", ", ".join(d.name for d in devs) or "none",
              "max token add laptop   (then open the printed link)"))
    keys = [p.name for p in cfg.online.providers if p.api_key]
    add(Check("Online providers", "ok" if keys else "warn", ", ".join(keys) or "no API keys (ONLINE mode will stay local)",
              "Add free keys to .env (see .env.example)"))
    env = PROJECT_ROOT / ".env"
    add(Check(".env file", "ok" if env.exists() else "warn", str(env) if env.exists() else "missing", "copy .env.example .env"))
    return out


def main(cfg: Config) -> int:
    if sys.platform == "win32":
        os.system("")  # enable ANSI colours in the Windows console
    checks = run_checks(cfg)
    width = max(len(c.name) for c in checks) + 2
    print("\nMAX doctor\n")
    for c in checks:
        print(f"  {_mark(c.status)} {c.name.ljust(width)} {c.detail}")
        if c.status != "ok" and c.fix:
            print(f"         {DIM}{' ' * width} fix: {c.fix}{RESET}")
    fails = sum(c.status == "fail" for c in checks)
    warns = sum(c.status == "warn" for c in checks)
    print()
    if fails:
        print(f"  {RED}{fails} problem(s){RESET}, {warns} warning(s).")
    elif warns:
        print(f"  {GREEN}Core is healthy{RESET} - {warns} optional item(s) to finish.")
    else:
        print(f"  {GREEN}All green.{RESET}")
    return 1 if fails else 0
