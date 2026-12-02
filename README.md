<div align="center">

<img src=".github/assets/banner.svg" alt="MAX: a private, voice-first AI assistant that runs on your own PC" width="100%">

<br>

[![CI](https://img.shields.io/github/actions/workflow/status/Software-Cookie/MAX-AI-Assistant/ci.yml?branch=main&style=for-the-badge&label=CI&logo=githubactions&logoColor=white)](https://github.com/Software-Cookie/MAX-AI-Assistant/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-33424f?style=for-the-badge&logo=python&logoColor=FFD43B)
![FastAPI](https://img.shields.io/badge/FastAPI-33424f?style=for-the-badge&logo=fastapi&logoColor=009688)
![Ollama](https://img.shields.io/badge/Ollama-33424f?style=for-the-badge&logo=ollama&logoColor=white)
![Windows](https://img.shields.io/badge/Windows-33424f?style=for-the-badge&logo=windows11&logoColor=0078D4)
![Tailscale](https://img.shields.io/badge/Tailscale-33424f?style=for-the-badge&logo=tailscale&logoColor=white)

**[Requirements](#1-what-you-need) · [Install](#2-install-once-about-1-hour-mostly-downloads) · [Run](#3-run-max) · [Use it](#4-use-it) · [Phone and iPad](#6-phone-and-ipad) · [Help](#8-if-something-doesnt-work)**

</div>

<br>

MAX runs on your own Windows PC. You talk to it ("Hey Max…") or type to it, and it answers, controls your
laptop, makes images and remembers past conversations. Your phone and iPad can use it too, privately, over
Tailscale.

- **Private by default.** OFFLINE mode keeps everything on your PC. In ONLINE mode MAX can use free cloud
  models and the internet, and it tells you every time something leaves the PC.
- **Free models.** Qwen3 through Ollama (brain), Whisper (hearing), Kokoro (voice), ComfyUI (images).

---

## 1. What you need

| | Minimum | Recommended |
|---|---|---|
| Windows | 10 or 11 with `winget` | Windows 11 |
| Graphics card | none (runs on CPU, slowly) | NVIDIA with 4 GB+ video memory |
| Memory (RAM) | 8 GB | 16 GB |
| Free disk space | 25 GB | 40 GB on an SSD |
| Internet | for the one-time download (~17 GB) | |

## 2. Install (once, about 1 hour, mostly downloads)

1. Download or clone this repository, for example to `D:\MAX-app`:

   ```powershell
   git clone https://github.com/Software-Cookie/MAX-AI-Assistant.git D:\MAX-app
   ```

2. Open **PowerShell** in that folder (in File Explorer: *File → Open Windows PowerShell*).
3. Run:

   ```powershell
   powershell -ExecutionPolicy Bypass -File setup\install.ps1
   ```

   Useful options: `-DataDir E:\MAX` (where chats, models and images are stored; the default is `D:\MAX`),
   `-SkipImages` (no image generation), `-SkipTailscale` (no phone/iPad access).

The installer sets up Python, Ollama, ComfyUI and Tailscale, downloads the right models for your graphics
card, then runs a health check. It's safe to run again if anything fails halfway.

## 3. Run MAX

**Start everything with one command:**

```powershell
powershell -ExecutionPolicy Bypass -File setup\start.ps1
```

Or step by step:

```powershell
.venv\Scripts\max doctor     # health check: every line should say OK
.venv\Scripts\max serve      # starts MAX (the log says "listening for 'Hey Max'")
```

**Open the app on this PC.** In a second PowerShell window:

```powershell
.venv\Scripts\max token add laptop
```

Open the `http://127.0.0.1:8765/#token=…` link it prints. Your browser remembers it. Click the install
icon in the address bar to get MAX as its own app window.

**Start MAX automatically when you log in:**

```powershell
powershell -ExecutionPolicy Bypass -File setup\autostart.ps1           # turn on
powershell -ExecutionPolicy Bypass -File setup\autostart.ps1 -Remove   # turn off
```

## 4. Use it

| Say or type | What happens |
|---|---|
| "Hey Max, open Spotify and set volume to 30" | Done on the laptop in about a second |
| "What's on my screen?" | MAX looks at the screen and explains it |
| "Make an image of a lighthouse at dusk" | Image appears in **Images** when ready |
| "Remember that my name is Siva" | Saved to long-term memory |
| "Go online" / "Go offline" | Switches mode (MAX says it out loud) |
| "Search the internet for today's weather in Hyderabad" | ONLINE only: searches, reads the page, cites it |
| "What did we talk about the GPU upgrade?" | Finds the earlier chats, by headline and date |
| "What did we work on this week?" | Lists recent chats with summaries |

Risky actions (deleting files, shutting down, running commands) always ask "confirm?" first. After MAX
reads a web page or the screen, even typing and opening things need your confirmation, so text on a
website can't take control of your PC. Every action is logged under **Activity**.

**Your chat history:** every conversation is saved in `D:\MAX\data\max.db`. A readable index of all chats
(headline, date, summary) is written to `D:\MAX\memory\chat_index.md` with each daily backup, or right
away with `.venv\Scripts\max backup`.

## 5. Optional: keys for ONLINE mode

Copy `.env.example` to `.env` and fill in only what you want. All have free tiers.

| Key | Gives MAX |
|---|---|
| `BRAVE_API_KEY` | Internet search ([free key](https://api-dashboard.search.brave.com)) |
| `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY` | Faster, smarter answers for hard questions |
| `POLLINATIONS_API_KEY`, `HF_TOKEN` | Cloud image generation if your GPU is busy or too small |

Without keys MAX still works fully offline. Restart MAX after editing `.env`.

## 6. Phone and iPad

MAX only listens on your PC. Phones reach it privately through Tailscale (never public internet):

1. Install Tailscale on the PC, phone and iPad, signed in to the same account.
2. In the Tailscale admin console → **DNS**: enable **MagicDNS** and **HTTPS Certificates**.
3. On the PC: `tailscale serve --bg 8765`
4. `.venv\Scripts\max token add phone`, then open the printed link (or scan the QR code) on the phone.
5. Android: Chrome menu → *Install app*. iPad: Share → *Add to Home Screen*.

Lost a device? `.venv\Scripts\max token revoke phone`.

## 7. Everyday commands

```powershell
.venv\Scripts\max serve           # run MAX
.venv\Scripts\max doctor          # check everything
.venv\Scripts\max chat            # chat in the terminal
.venv\Scripts\max token list      # paired devices
.venv\Scripts\max backup          # back up chats + memory now (also automatic, daily)
.venv\Scripts\max bench-images    # how fast images are on your GPU
```

## 8. If something doesn't work

Run `.venv\Scripts\max doctor` first. It names the broken part and how to fix it. Logs are in
`D:\MAX\logs\max.log`. Common fixes are in [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md).

More detail: [docs/SETUP.md](docs/SETUP.md) (full setup), [docs/USAGE.md](docs/USAGE.md) (all voice
commands), [docs/IMAGES.md](docs/IMAGES.md) (image models).


<div align="center">
<br>
<img src=".github/assets/footer.svg" width="100%" alt="">
<sub>Built by <a href="https://github.com/Software-Cookie">Sivaprasad Pearlapaati</a> · <a href="https://sivaprasad.live">sivaprasad.live</a></sub>
</div>
