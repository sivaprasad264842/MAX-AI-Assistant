# MAX

Private personal AI assistant. Runs on your own laptop; your phone and iPad connect to it over
your private Tailscale network. Free and open-source models only. Nothing leaves the laptop
unless you switch to ONLINE mode, and MAX says so out loud when a request goes online.

- **Voice**: "Hey Max…", natural voice (Kokoro), interrupt any time, follow-ups without the wake word
- **Brain**: Qwen3 via Ollama with memory of past chats and facts ("Max, remember that…")
- **Laptop control**: apps, windows, volume, brightness, media, files, screenshots, screen reading,
  typing, scripts, power — risky actions need a spoken or tapped "yes, confirm"; every action is logged
- **Images**: local ComfyUI first (models picked for your GPU: DreamShaper/Realistic Vision on 4 GB,
  FLUX.2 [klein] / Z-Image / Qwen-Image / FLUX.2 [dev] on bigger cards), automatic fallback to free cloud
  (Pollinations, Hugging Face), Fast / Quality / Photoreal presets, live progress, cancel, HD 2× upscale,
  prompt enhancer, gallery with full metadata — see [docs/IMAGES.md](docs/IMAGES.md)
- **Everywhere**: one installable web app (PWA) for laptop, Android and iPad

```
phone / iPad / laptop browser ──(Tailscale HTTPS)──► MAX Core (FastAPI, 127.0.0.1:8765)
laptop mic ─────────────────────────────────────────►   ├─ wake word + VAD + Whisper STT
                                                        ├─ agent loop ─► Ollama (local)  / free cloud (ONLINE)
                                                        ├─ tools (allowlist, confirm, audit)
                                                        ├─ memory (SQLite + embeddings)
                                                        ├─ ImageService ─► ComfyUI (local, on demand)
                                                        │                └► Pollinations / HF (fallback)
                                                        └─ Kokoro TTS ─► speaker of the device you used
```

Start here: [docs/SETUP.md](docs/SETUP.md) · Daily use: [docs/USAGE.md](docs/USAGE.md) ·
Images: [docs/IMAGES.md](docs/IMAGES.md) · Problems: [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)

```powershell
powershell -ExecutionPolicy Bypass -File setup\install.ps1   # once
.venv\Scripts\max doctor                                     # check everything
.venv\Scripts\max serve                                      # run (or setup\autostart.ps1)
powershell -ExecutionPolicy Bypass -File setup\start.ps1     # or: Ollama + ComfyUI + MAX in one go
.venv\Scripts\max bench-images --fallback                   # time image presets on your GPU, test fallback
```

Optional free cloud fallback for images: put `POLLINATIONS_API_KEY` (enter.pollinations.ai) and/or
`HF_TOKEN` in `.env`. Adding image models / LoRAs and troubleshooting OOM, CUDA and speed:
[docs/IMAGES.md](docs/IMAGES.md), [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md#images).

## Layout

```
core/     server, agent loop, sessions (voice state machine), intents, config, CLI, doctor
voice/    VAD, Whisper STT, wake word, Kokoro TTS, laptop mic/speaker
llm/      Ollama + OpenAI-compatible cloud clients, router
tools/    registry (risk levels, audit) + windows/ + clients/ (phone, iPad)
gen/      ImageService, providers/ (local ComfyUI, Pollinations, HF), hard content blocks, job queue
workflows/ ComfyUI API-format workflow templates (fast, quality, photoreal, zimage, flux2, ...)
memory/   SQLite store, recall, summaries
clients/  pwa/ (installable web app)
scripts/  your allowlisted automation scripts
setup/    install.ps1, start.ps1, autostart.ps1, hardware_probe.py, download_models.py
tests/    pytest suite
```
