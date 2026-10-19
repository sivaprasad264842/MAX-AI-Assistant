# Using MAX

## Talking to MAX

- **Laptop**: just say **"Hey Max"** followed by your request — "Hey Max, open VS Code and set
  volume to 30". After MAX answers you have about 6 seconds to follow up without the wake word.
- **Phone / iPad / browser**: tap the mic, speak, and MAX answers out loud. Tap again to finish
  early. Turn on **Hands-free** in Settings to listen for "Hey Max" while the app is open.
- **Interrupt**: start talking while MAX speaks (phone/iPad/browser), or say "Hey Max, stop"
  on the laptop (laptop speakers have no echo cancellation, so plain speech doesn't interrupt there).
- **Typing** works everywhere. Turn on *Voice replies* in Settings to hear typed answers.

Simple laptop commands run instantly without the AI model: open/close/switch apps, volume,
mute, brightness, play/pause/next, screenshot, lock, shutdown/restart (with confirmation).
They can be chained with "and" / "then".

## Things to try

| Say | What happens |
|---|---|
| "Open Spotify, then volume up" | instant commands |
| "What's using my CPU? / How's my laptop doing?" | `system_stats` |
| "Read my screen — what does this error mean?" | screenshot → local vision model |
| "Find my resume PDF" → "open the first one" | file search + open |
| "Make a note: buy milk and eggs" | saved to `D:\MAX\notes` |
| "Type 'see you at 5' " | types into the focused window |
| "Run my morning script" | runs `scripts\morning.ps1` (allowlisted folder) |
| "Make an image of a red fox in snow, watercolour" | background job, MAX announces it, see Images |
| "Generate 4 photoreal images of a lighthouse, 16:9" | batch of 4, Photoreal preset, wide |
| "Make a quality image of an old library and enhance the prompt" | Quality preset + prompt enhancer |
| "Generate an image of a koi pond using the cloud" | skips the laptop GPU (Pollinations / HF) |
| "Make it night time" | edits the latest image |
| "Remember that my sister's name is Anu" / "What do you know about me?" / "Forget my sister" | long-term memory |
| "Go online" / "Go offline" | switch modes |
| Phone: "Turn on the flashlight", "Open WhatsApp" | phone actions (tap the card) |
| iPad: "Set a timer for 10 minutes" | runs the *Max Timer* shortcut |

## Images

The **Images** tab has the full controls: preset (**Fast** / **Quality** / **Photoreal**), shape, 1–4 images,
engine (**Auto** / **This laptop** / **Cloud**), negative prompt, seed (+ "Reuse last seed"), and
**Enhance prompt** (MAX's own LLM rewrites a short idea into a detailed prompt; the final prompt is shown).
Jobs show a live progress bar and a **Cancel** button, in the Images tab and in the chat of the device that
asked. Tap an image for its prompt, seed, model, engine and time, then **Variation** (same prompt, new
seed), **HD** (2× upscale on the laptop), **Use settings**, **Edit**, **Share**, **Download** or **Delete**.
Every image is saved in `D:\MAX\media\images` with a `.json` file next to it holding all its settings.
Details, models per GPU and adding models: [IMAGES.md](IMAGES.md).

## Safety

- Every tool is on an allowlist with a risk level. **Confirm** tools (delete → Recycle Bin, move,
  sleep, shutdown, restart, arbitrary PowerShell) wait for "yes, confirm" (voice) or the Confirm
  button. Anything else, or no answer within 45 s, cancels.
- `run_script` only runs files inside `scripts\`. Arbitrary commands always show the exact
  command and need confirmation.
- `close_app` closes the front window politely (apps still ask to save); "close all X windows"
  closes every window of that app.
- Every action is written to `D:\MAX\logs\audit.jsonl` and shown in the **Activity** tab.

## Modes

- **Offline** (default): everything stays on the laptop.
- **Online**: complex questions go to free cloud models (Gemini → Groq → OpenRouter), with a
  spoken "Going online" each time and automatic fallback to local. Screen reading always stays local.

## Command line

```
max serve [--no-voice] [--no-mic]   run MAX
max doctor                          check every component
max chat                            terminal chat with the running MAX
max token add|list|revoke NAME      pair / unpair devices
max probe                           hardware + chosen models
max download                        fetch / resume models
max backup                          back up chats + memory now (also automatic daily)
max say "text"                      test the voice
max bench                           voice latency benchmark
```

## Changing things

All settings are in `config.yaml`: voice (`tts_voice`: am_michael, am_adam, bm_george, af_heart, hf_alpha
for Hindi…), wake phrases, silence timeout, image size/steps, memory limits, which models each
hardware profile uses. Restart MAX after editing.
