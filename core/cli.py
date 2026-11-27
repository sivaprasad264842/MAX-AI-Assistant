"""`max` command line: serve, doctor, probe, download, chat, token, backup, say, bench."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys

from core.config import PROJECT_ROOT, get_config

NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def _tailscale_host() -> str | None:
    exe = "tailscale"
    if sys.platform == "win32" and os.path.exists(r"C:\Program Files\Tailscale\tailscale.exe"):
        exe = r"C:\Program Files\Tailscale\tailscale.exe"
    try:
        out = subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=8, creationflags=NO_WINDOW)
        name = json.loads(out.stdout).get("Self", {}).get("DNSName", "").rstrip(".")
        return name or None
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return None


def _cli_token(cfg) -> str:  # noqa: ANN001
    """A token for local CLI use, kept in the private data folder."""
    from core.auth import DeviceRegistry

    p = cfg.data_dir / "data" / "cli_token"
    reg = DeviceRegistry(cfg.data_dir / "data" / "devices.json")
    if p.exists():
        tok = p.read_text(encoding="utf-8").strip()
        if reg.verify(tok):
            return tok
    tok = reg.add("cli")
    p.write_text(tok, encoding="utf-8")
    return tok


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from core.app import Max
    from core.logging_setup import setup_logging
    from core.server import check_port_free, create_app

    cfg = get_config()
    cfg.ensure_dirs()
    if sys.stdout is None or sys.stderr is None:  # started with pythonw (autostart): no console
        out = open(cfg.logs_dir / "console.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stdout or out
        sys.stderr = sys.stderr or out
    setup_logging(cfg.logs_dir, console=not args.quiet)
    if cfg.server.host in ("0.0.0.0", "::"):
        print("Refusing to bind to all interfaces. Use 127.0.0.1 and `tailscale serve`.")
        return 2
    if not check_port_free(cfg.server.host, cfg.server.port):
        print(f"Port {cfg.server.port} is busy - MAX is probably already running.")
        return 1
    if args.no_mic:
        cfg.voice.local_mic = False
    if args.images_engine:
        cfg.images.engine = args.images_engine
    app = Max(cfg, with_voice=not args.no_voice)
    api = create_app(app)
    print(f"MAX listening on http://{cfg.server.host}:{cfg.server.port}  (Ctrl+C to stop)")
    uvicorn.run(api, host=cfg.server.host, port=cfg.server.port, log_level="warning", ws_max_size=4 * 1024 * 1024)
    return 0


def cmd_doctor(_: argparse.Namespace) -> int:
    from core.doctor import main

    return main(get_config())


def cmd_probe(_: argparse.Namespace) -> int:
    import runpy

    runpy.run_path(str(PROJECT_ROOT / "setup" / "hardware_probe.py"), run_name="__main__")
    return 0


def cmd_download(args: argparse.Namespace) -> int:
    from core.downloads import run

    extra = [m.strip() for m in (args.model or []) for m in m.split(",") if m.strip()]
    return run(skip_images=args.skip_images, skip_ollama=args.skip_ollama, image_models=extra,
               images_only=args.images)


def cmd_token(args: argparse.Namespace) -> int:
    from core.auth import DeviceRegistry

    cfg = get_config()
    reg = DeviceRegistry(cfg.data_dir / "data" / "devices.json")
    if args.action == "list":
        for d in reg.list():
            print(f"  {d.name}")
        return 0
    if args.action == "revoke":
        if not args.name:
            print("usage: max token revoke NAME")
            return 2
        print("revoked" if reg.revoke(args.name) else "no such device")
        return 0
    if not args.name:
        print("usage: max token add NAME   (e.g. phone, ipad, laptop)")
        return 2
    tok = reg.add(args.name)
    local = f"http://127.0.0.1:{cfg.server.port}/#token={tok}"
    print(f"\nDevice '{args.name}' added. Open this link on that device once; it remembers the token.\n")
    print(f"  On this laptop : {local}")
    host = _tailscale_host()
    if host:
        remote = f"https://{host}/#token={tok}"
        print(f"  Over Tailscale : {remote}\n")
        try:
            import qrcode

            q = qrcode.QRCode(border=1)
            q.add_data(remote)
            q.print_ascii(invert=True)
        except Exception:  # noqa: BLE001
            pass
    else:
        print("  (Tailscale not connected - see docs/SETUP.md, step 'Phone and iPad')")
    print("\nThe token is shown only once. Revoke with: max token revoke", args.name)
    return 0


def cmd_backup(_: argparse.Namespace) -> int:
    from core.state import State
    from memory.store import Store

    cfg = get_config()
    cfg.ensure_dirs()
    store = Store(cfg.db_path)
    import time

    d = cfg.data_dir / "backups"
    dest = d / f"max_{time.strftime('%Y%m%d_%H%M%S')}.db"
    store.backup_to(dest)
    from memory.journal import write_chat_index

    n = write_chat_index(store, cfg.data_dir / "memory" / "chat_index.md")
    store.close()
    print(f"Chat index: {cfg.data_dir / 'memory' / 'chat_index.md'} ({n} chats)")
    State(cfg.data_dir / "data" / "state.json").set("last_backup", time.time())
    print(f"Backup written: {dest}")
    return 0


def cmd_say(args: argparse.Namespace) -> int:
    import sounddevice as sd

    from voice.tts import TTS

    cfg = get_config()
    m = cfg.models_dir / "kokoro"
    tts = TTS(m / cfg.voice.tts_model, m / "voices-v1.0.bin", args.voice or cfg.voice.tts_voice, cfg.voice.tts_speed)
    pcm = tts.synth(" ".join(args.text) or "Hello, I'm Max.")
    sd.play(pcm, tts.sample_rate)
    sd.wait()
    return 0


def cmd_bench_images(args: argparse.Namespace) -> int:
    from core.bench_images import run

    return run(args)


def cmd_bench(_: argparse.Namespace) -> int:
    from core.bench import main

    return asyncio.run(main(get_config()))


def cmd_chat(args: argparse.Namespace) -> int:
    return asyncio.run(_chat(args))


async def _chat(args: argparse.Namespace) -> int:
    import websockets

    cfg = get_config()
    tok = _cli_token(cfg)
    url = f"ws://127.0.0.1:{cfg.server.port}/ws?token={tok}"
    try:
        ws = await websockets.connect(url, max_size=8 * 1024 * 1024)
    except OSError:
        print("MAX isn't running. Start it with: max serve")
        return 1
    if sys.platform == "win32":
        os.system("")
    print("Connected to MAX. Type a message; /new for a new chat, /quit to exit.\n")
    await ws.send(json.dumps({"type": "hello", "platform": "windows"}))
    done = asyncio.Event()
    pending_confirm: dict[str, str] = {}

    async def reader() -> None:
        async for raw in ws:
            if isinstance(raw, bytes):
                continue
            ev = json.loads(raw)
            t = ev.get("type")
            if t == "delta":
                print(ev["text"], end="", flush=True)
            elif t == "assistant_end":
                print("\n")
                done.set()
            elif t == "tool" and ev.get("status") == "running":
                print(f"\033[2m[{ev['name']}]\033[0m ", end="", flush=True)
            elif t == "notice":
                print(f"\033[33m{ev['text']}\033[0m")
            elif t == "error":
                print(f"\033[31m{ev['text']}\033[0m")
                done.set()
            elif t == "confirm_request":
                pending_confirm["id"] = ev["id"]
                print(f"\n\033[33mConfirm: {ev['summary']}? [y/N] \033[0m", end="", flush=True)
                done.set()

    rt = asyncio.create_task(reader())
    conv: str | None = None
    try:
        while True:
            line = (await asyncio.to_thread(input, "> " if not pending_confirm else "")).strip()
            if pending_confirm:
                cid = pending_confirm.pop("id")
                done.clear()
                await ws.send(json.dumps({"type": "confirm", "id": cid, "approved": line.lower() in ("y", "yes")}))
                await done.wait()
                continue
            if not line:
                continue
            if line in ("/quit", "/exit"):
                break
            if line == "/new":
                await ws.send(json.dumps({"type": "select_conversation", "id": None}))
                conv = None
                print("(new chat)")
                continue
            done.clear()
            await ws.send(json.dumps({"type": "chat", "text": line, "conversation_id": conv}))
            await done.wait()
    except (EOFError, KeyboardInterrupt):
        pass
    finally:
        rt.cancel()
        await ws.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="max", description="MAX personal assistant")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run MAX core")
    s.add_argument("--no-voice", action="store_true", help="don't load speech models")
    s.add_argument("--no-mic", action="store_true", help="don't listen on the laptop mic")
    s.add_argument("--quiet", action="store_true", help="log to file only")
    s.add_argument("--images-engine", choices=["auto", "keep", "ondemand"],
                   help="keep ComfyUI running with MAX, or start it per image (default: config images.engine)")
    s.set_defaults(fn=cmd_serve)
    sub.add_parser("doctor", help="check all components").set_defaults(fn=cmd_doctor)
    sub.add_parser("probe", help="show hardware and chosen models").set_defaults(fn=cmd_probe)
    d = sub.add_parser("download", help="download models for this machine")
    d.add_argument("--skip-images", action="store_true")
    d.add_argument("--skip-ollama", action="store_true")
    d.add_argument("--images", action="store_true", help="only image models")
    d.add_argument("--model", action="append", help="extra image model key(s) from config.yaml, e.g. flux2-klein-4b")
    d.set_defaults(fn=cmd_download)
    sub.add_parser("chat", help="chat with the running MAX in the terminal").set_defaults(fn=cmd_chat)
    t = sub.add_parser("token", help="manage device tokens")
    t.add_argument("action", choices=["add", "list", "revoke"])
    t.add_argument("name", nargs="?")
    t.set_defaults(fn=cmd_token)
    sub.add_parser("backup", help="back up memory and chats now").set_defaults(fn=cmd_backup)
    sy = sub.add_parser("say", help="speak text with the configured voice")
    sy.add_argument("text", nargs="*")
    sy.add_argument("--voice")
    sy.set_defaults(fn=cmd_say)
    sub.add_parser("bench", help="voice-loop latency benchmark").set_defaults(fn=cmd_bench)
    bi = sub.add_parser("bench-images", help="time every image preset/provider on this machine; test fallback")
    bi.add_argument("--presets", default="fast,quality,photoreal")
    bi.add_argument("--no-local", action="store_true", help="skip the laptop GPU")
    bi.add_argument("--no-cloud", action="store_true", help="skip cloud providers")
    bi.add_argument("--fallback", action="store_true", help="also stop ComfyUI mid-image and check the fallback")
    bi.add_argument("--prompt", default="a red fox sitting in fresh snow at golden hour, detailed fur, natural light")
    bi.set_defaults(fn=cmd_bench_images)
    args = p.parse_args(argv)
    try:
        return int(args.fn(args) or 0)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
