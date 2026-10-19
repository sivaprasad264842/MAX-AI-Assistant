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

## Images (ComfyUI)

| Symptom | Fix |
|---|---|
| "ComfyUI is not installed" | Run `setup\install.ps1` (without `-SkipImages`). |
| "Missing checkpoint" | `max download` (resumes the image model download: 2.1 GB DreamShaper LCM on 4 GB GPUs, 7 GB SDXL Turbo on 8 GB+). |
| Black or noisy images on GTX 16xx cards | Add `"--force-fp32"` (or `"--fp32-vae"`) to `images.comfy_args` in `config.yaml`. |
| Out of memory / ComfyUI crashed | Lower `profiles[*].image_size` to 512, add `"--lowvram"` to `comfy_args`, close other GPU apps. See `logs\comfyui.log`. |
| Images take minutes and the laptop crawls | The image model doesn't fit in VRAM/RAM and Windows is swapping (especially from a hard disk). Use the 4 GB profile's DreamShaper LCM instead of SDXL, close big apps, or move `D:\MAX\ComfyUI\models` to the SSD. |
| First image takes 1–2 minutes | ComfyUI is starting and loading the model; images right after are faster. It stops itself after `idle_shutdown_min` minutes to free memory. |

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
