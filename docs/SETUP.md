# Setting up MAX

This rebuilds MAX from scratch on a Windows 10/11 laptop. Allow about 1 hour, most of it
downloads (~17 GB).

## What you need

| | Minimum | This build was tuned on |
|---|---|---|
| GPU | none (CPU profile) — NVIDIA 4 GB+ recommended | GTX 1650, 4 GB |
| RAM | 8 GB | 16 GB |
| Disk | 25 GB free on the data drive | `D:` |
| OS | Windows 10/11 with `winget` | Windows 11 |

`setup\hardware_probe.py` picks the model sizes automatically (see `profiles` in `config.yaml`).

### What to expect on a GTX 1650 / 16 GB laptop (measured)

| | Time |
|---|---|
| Simple command ("open notepad and set volume to 30") | under 1 s after it's understood |
| End of your speech → MAX starts talking | about 2.5–3.5 s |
| Speech recognition (Whisper small, GPU) | about 0.6 s |
| First image after ComfyUI starts / next images (within 3 min) | about 2 min / about 17 s (Fast preset; measured before the image rework; re-measure with `max bench-images`) |
| Reading the screen (2B vision model on CPU; first use loads it, ~2 min) | about 35 s |
| First answer after an image | up to about 60 s (the brain reloads into the GPU) |

For best speed: keep the laptop plugged in, set Windows power mode to **Best performance** and
Armoury Crate to **Performance** (Power saver halves the GPU clock), and close GPU-heavy apps.
Keeping the model files on the SSD instead of a hard disk makes reloads much faster.

## 1. Install

Open PowerShell in the project folder:

```powershell
powershell -ExecutionPolicy Bypass -File setup\install.ps1
# options: -DataDir E:\MAX   -SkipImages   -SkipTailscale   -SkipModels
```

The installer (safe to re-run):

1. creates `.venv` with Python 3.12 and installs MAX,
2. installs Ollama if needed and stores its models in `<DataDir>\models\ollama`,
3. installs ComfyUI with CUDA PyTorch in `<DataDir>\ComfyUI` (its own venv),
4. installs Tailscale,
5. downloads the models for your hardware (`setup\download_models.py`, resumable),
6. runs `max doctor`.

Everything personal lives in the data folder (default `D:\MAX`):
`data\max.db` (chats, memory), `media\` (images, screenshots), `logs\` (including `audit.jsonl`),
`backups\` (daily, last 14 kept), `models\`, `notes\`.

## 2. Check and run

```powershell
.venv\Scripts\max doctor     # every line should be OK; WARN lines are optional extras
.venv\Scripts\max serve      # starts MAX; says "listening for 'Hey Max'" in the log
```

Pair the laptop's own browser:

```powershell
.venv\Scripts\max token add laptop
```

Open the printed `http://127.0.0.1:8765/#token=…` link once. The browser remembers the token
(click the install icon in the address bar to get a MAX app window).

Terminal chat (uses the running server): `.venv\Scripts\max chat`

**Start everything with one command** (Ollama + ComfyUI + MAX):

```powershell
powershell -ExecutionPolicy Bypass -File setup\start.ps1              # -Images keep|ondemand, -Hidden, -NoMic
```

**Images:** `max doctor` lists each image preset's model; `max bench-images` times every preset on your GPU
and each cloud provider (`--fallback` also kills ComfyUI mid-image to check the cloud fallback). Optional
cloud fallback keys go in `.env` (`POLLINATIONS_API_KEY`, `HF_TOKEN`). Models per GPU, adding models and
LoRAs: [IMAGES.md](IMAGES.md).

## 3. Start automatically at logon

```powershell
powershell -ExecutionPolicy Bypass -File setup\autostart.ps1          # enable
powershell -ExecutionPolicy Bypass -File setup\autostart.ps1 -Remove  # disable
```

MAX runs hidden in your user session (it needs your desktop for the mic and app control).
Logs: `D:\MAX\logs\max.log`.

## 4. Phone and iPad (private, over Tailscale)

MAX only listens on `127.0.0.1`. Other devices reach it through Tailscale's HTTPS proxy, which is
private to your tailnet (never use `tailscale funnel`). HTTPS is required: browsers only allow the
microphone on secure pages.

1. Install Tailscale on the laptop, the phone (Play Store) and the iPad (App Store). Log in with
   the same account on all three.
2. In the Tailscale admin console → **DNS**: enable **MagicDNS** and **HTTPS Certificates**.
3. On the laptop:
   ```powershell
   tailscale serve --bg 8765
   tailscale serve status        # shows https://<laptop>.<tailnet>.ts.net
   ```
4. Create a token per device and open the printed `https://…ts.net/#token=…` link on it
   (a QR code is printed too):
   ```powershell
   .venv\Scripts\max token add phone
   .venv\Scripts\max token add ipad
   ```
5. Install the app:
   - **Android (Chrome)**: menu → *Install app* / *Add to Home screen*.
   - **iPad (Safari)**: Share → *Add to Home Screen*.

Revoke a lost device: `max token revoke phone`.

### iPad Shortcuts (optional)

iPadOS doesn't let one app control another, so MAX sends iPad actions as Apple Shortcuts that
the iPad runs after one tap on the card MAX shows. Create these in the Shortcuts app (exact names):

| Shortcut name | Actions inside it | Say |
|---|---|---|
| `Max Timer` | *Receive text input* → *Start Timer* for (Shortcut Input) minutes | "set a timer for 10 minutes" |
| `Max Music` | *Play Music* (or a playlist) | "play some music" |
| `Max Focus` | *If* input is `on` → *Set Focus* on, *Otherwise* → off | "turn on focus" |

MAX can also open iPad apps that support links (Music, YouTube, Maps, Notes, Calendar, Spotify…).

**What the iPad can't do:** change system volume or brightness, read notifications, control
other apps, or listen for "Hey Max" in the background or with the screen off. Hands-free mode
works only while the MAX app is open on screen.

### Android notes

From the web app MAX can open apps (YouTube, WhatsApp, Spotify, Maps, dialer…), toggle the
flashlight (Chrome asks for camera permission once), share images and open the dialer. Alarms,
reading notifications and controlling other apps' media need a native companion app; the web app
can't do those.

## 5. ONLINE mode (optional, free tiers)

Copy keys into `.env` (see `.env.example`) — any or none:

- Gemini (Google AI Studio): `GEMINI_API_KEY`
- Groq: `GROQ_API_KEY`
- OpenRouter: `OPENROUTER_API_KEY`

Say "Max, go online" / "Max, go offline", or tap the mode pill. In ONLINE mode only long or
complex questions go to the cloud (set `online.policy: always` to send everything). MAX says
"Going online" before any request leaves the laptop and falls back to local models on errors
or rate limits. Model names change often; edit `online.providers` in `config.yaml` if a
provider reports an unknown model.

## 6. Custom "Hey Max" model (optional, lower CPU)

By default a tiny Whisper model spots "Hey Max" (no training needed). For a dedicated
wake-word model, train one with openWakeWord's automatic training notebook
(github.com/dscripka/openWakeWord → *Training New Models*), then:

```powershell
.venv\Scripts\pip install openwakeword
```
and set `voice.openwakeword_model: D:/MAX/models/hey_max.onnx` in `config.yaml`.

## 7. Moving to a new machine

1. Run the installer on the new machine.
2. Stop MAX on both machines and copy `D:\MAX\data` (and optionally `media`, `notes`, `backups`).
3. Copy your `.env` and `config.yaml`.
4. `max doctor`.

To restore a backup instead: stop MAX and copy `backups\max_<date>.db` over `data\max.db`.
