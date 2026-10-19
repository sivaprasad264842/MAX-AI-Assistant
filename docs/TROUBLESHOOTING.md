# Troubleshooting

Start with `max doctor`; it names the broken part and the fix. Logs: `D:\MAX\logs\max.log`
(server), `comfyui.log` (images), `audit.jsonl` (actions).

## Voice

| Symptom | Fix |
|---|---|
| MAX doesn't react to "Hey Max" on the laptop | Check `max.log` for "listening for 'Hey Max'". If it says the mic is unavailable, set `voice.input_device` in `config.yaml` to part of your mic's name (list them: `.venv\Scripts\python -c "import sounddevice; print(sounddevice.query_devices())"`). Speak a little louder or closer; say it as two clear words. |
| Wake word triggers by itself | Remove `"hi max"` / `"okay max"` from `voice.wake_phrases`, or train a dedicated openWakeWord model (SETUP §6). |
| MAX hears itself / interrupts itself on laptop speakers | Use headphones, or keep `barge_in_local: wake` (interrupt by saying "Hey Max, stop"). |
| Replies are slow to start | Windows **Power saver** and ASUS Armoury Crate *Silent* mode cap the GPU (a GTX 1650 was measured at 840 of 1785 MHz, "power cap + thermal"). Plug in, set Windows power mode to *Best performance* and Armoury Crate to *Performance*/*Turbo*, keep the vents clear. `nvidia-smi -q -d PERFORMANCE` shows active throttle reasons. Run `max bench` to see which stage is slow. |
| Very slow first answer in a new session (~20 s) | The GPU must read the ~2,700-token instructions + tool list once (about 120 tokens/s on a throttled GTX 1650). MAX pre-loads this at start-up and after image jobs, so normally you won't notice it; if you do, wait for "warmed … (prompt cache primed)" in `max.log`. |
| Whisper says "on GPU unavailable … using base on CPU" | The CUDA libraries come from ComfyUI's PyTorch. Run `setup\install.ps1` (or `pip install nvidia-cublas-cu12 nvidia-cudnn-cu12` in `.venv`). CPU fallback still works, just slower. |
| Mic button on phone/iPad says it needs HTTPS | Open MAX through the `https://…ts.net` address from `tailscale serve status`, not `http://100.x.x.x`. |
| No sound on iPad | Tap anywhere in the app once (iOS only allows audio after a tap) and check the silent switch / volume. |
| Wrong words for Hindi/Telugu | Set `voice.language: null` (auto-detect) and use the `small` or larger Whisper model. |

## Brain (Ollama)

| Symptom | Fix |
|---|---|
| "I can't reach any language model" | Start Ollama (Start menu) and check `ollama list` shows the profile's model. `max download` pulls missing models. |
| First answer after start or after an image takes ~10–20 s | Normal: the model is loading into the GPU. Later answers start in under a second. |
| Answers are slow (< 10 words/s) | Another app is using GPU memory, so part of the model runs on the CPU. Close games/browsers with hardware acceleration, or lower `llm_ctx` in the profile. `ollama ps` shows the CPU/GPU split. |
| MAX says it did something but didn't | Simple commands use the deterministic parser and can't do this. For complex requests the small 4B model sometimes skips a tool call. Check the **Activity** tab for what actually ran; rephrase as a direct command, or use ONLINE mode for complex tasks. |

## Images

Every failed image says why, per provider (e.g. "this laptop ran out of GPU memory…; pollinations skipped
(MAX is in offline mode)"). `max doctor` checks every preset's model files; `max bench-images` times them.

| Symptom | Fix |
|---|---|
| "ComfyUI is not installed" | `setup\install.ps1` (without `-SkipImages`). |
| "model 'x' is missing …" | `max download --images --model x` (resumable). |
| "… is a GGUF file: install the ComfyUI-GGUF node" | Re-run `setup\install.ps1` (it clones city96/ComfyUI-GGUF into `ComfyUI\custom_nodes`). |
| **Out of memory** ("ran out of GPU memory", "ComfyUI crashed") | Use **Fast** or a smaller shape, 1 image at a time; close games/browsers using the GPU; on 4 GB keep `images.engine: ondemand`. For big models add `"--lowvram"` to `images.comfy_args` (or `"--novram"` as a last resort). See `D:\MAX\logs\comfyui.log`. |
| Black or noisy images on GTX 16xx | Add `"--fp32-vae"` (or `"--force-fp32"`, slower) to `images.comfy_args`. |
| **CUDA** errors / "Torch not compiled with CUDA" / runs on CPU | `max bench-images` prints ComfyUI's torch + CUDA. Update the NVIDIA driver (the cu128 PyTorch needs driver ≥ 570), then re-run `setup\install.ps1` (it reinstalls CUDA PyTorch if `torch.cuda.is_available()` is false). |
| **Slow** images | Plug in, Windows power mode *Best performance*, Armoury Crate *Performance/Turbo* (Power saver halves the GPU clock). Keep models on the SSD. First image after a start includes loading the model: `images.engine: keep` (or `setup\start.ps1 -Images keep`) keeps it cached. Too slow anyway → Auto falls back to the cloud after `images.local.generate_timeout_s` (online mode + a key). |
| Images take minutes and the laptop crawls | The model doesn't fit VRAM/RAM and Windows is swapping. Use the 4 GB profile's models; FLUX.2/Z-Image/SDXL need 6 GB+. |
| Pollinations: "key rejected" / 401 | Generation needs a key from enter.pollinations.ai in `.env` as `POLLINATIONS_API_KEY`. "out of credits" = daily/free pollen used up. |
| Cloud never used | MAX is in OFFLINE mode: Auto stays on the laptop. Switch online, or pick **Cloud** for that image. |
| "I can't create that…" | One of the two fixed content blocks (minors, real people). They are not configurable. |

## Phone / iPad

| Symptom | Fix |
|---|---|
| Can't open the https link | Tailscale must be connected on both devices; MagicDNS + HTTPS Certificates enabled in the admin console; `tailscale serve --bg 8765` on the laptop. |
| "This device's token was revoked" | `max token add <name>` and open the new link. |
| iPad shortcut does nothing | The shortcut name must match exactly (`Max Timer`, …). Tap the card MAX shows — iPadOS needs a tap to run shortcuts. |

## Server

| Symptom | Fix |
|---|---|
| "Port 8765 is busy" | MAX is already running (autostart). Stop it: `Stop-ScheduledTask -TaskName 'MAX Assistant'`, or end the `pythonw` process. |
| Web app shows a blank page | Hard-refresh (Ctrl+Shift+R). If you changed Python versions, reinstall: `setup\install.ps1`. |
| Lost or corrupted memory | Stop MAX, copy the newest `D:\MAX\backups\max_*.db` over `D:\MAX\data\max.db`, start MAX. |
