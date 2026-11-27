"""Isolated MAX server for load tests: throwaway data dir, fake (instant) LLM, no voice, no GPU.

It measures the web layer (FastAPI, WebSocket fan-out, SQLite, auth), NOT model speed: real chat and image
throughput is bounded by the one GPU (one LLM request at a time), which no web-layer change can raise.

    .venv\\Scripts\\python bench\\load_server.py --port 8799 --devices 5
    k6 run bench\\k6_journey.js
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import uvicorn  # noqa: E402

from core.app import Max  # noqa: E402
from core.config import Config, Profile  # noqa: E402
from core.server import create_app  # noqa: E402
from llm.base import LLMEvent  # noqa: E402
from llm.router import Router  # noqa: E402


class InstantLLM:
    """Streams a short canned answer word by word, like a (very fast) local model."""

    is_local = True
    name = "instant"

    def available(self) -> bool:
        return True

    async def stream(self, messages, tools=None, temperature=0.6):  # noqa: ANN001, ANN201
        for w in "Sure, here is a short answer from the load-test model.".split():
            yield LLMEvent("text", text=w + " ")
        yield LLMEvent("done")


def start_lag_watchdog(out: Path, threshold_s: float = 0.15) -> None:
    """Thread that notices when the event loop stops responding and records what the loop thread was doing."""
    import collections
    import threading
    import time
    import traceback

    main_id = threading.main_thread().ident
    counts: collections.Counter[str] = collections.Counter()

    def run() -> None:
        while not _LOOP:
            time.sleep(0.2)
        loop = _LOOP[0]
        while True:
            done = threading.Event()
            loop.call_soon_threadsafe(done.set)
            if not done.wait(threshold_s):
                frame = sys._current_frames().get(main_id)
                stack = traceback.extract_stack(frame) if frame else []
                ours = [f for f in stack if "MAX" in f.filename and "site-packages" not in f.filename
                        and "bench" not in f.filename]
                key = " <- ".join(f"{Path(f.filename).name}:{f.lineno} {f.name}" for f in reversed(ours[-4:])) \
                    or " <- ".join(f"{Path(f.filename).name}:{f.lineno} {f.name}" for f in reversed(stack[-4:]))
                counts[key] += 1
                out.write_text("\n".join(f"{n:5d}  {k}" for k, n in counts.most_common(25)), encoding="utf-8")
                done.wait(5)
            time.sleep(0.05)

    threading.Thread(target=run, daemon=True).start()


_LOOP: list = []


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8799)
    ap.add_argument("--devices", type=int, default=5)  # a real install pairs a handful
    ap.add_argument("--data", default="")
    a = ap.parse_args()
    root = Path(a.data or tempfile.mkdtemp(prefix="max-load-"))
    cfg = Config.model_validate({
        "paths": {"data": str(root / "max"), "comfyui": str(root / "comfy"), "scripts": str(root / "scripts")},
        "server": {"host": "127.0.0.1", "port": a.port},
        "profile": "test",
        "profiles": [Profile(name="test", llm="fake", llm_ctx=2048).model_dump()],
        "llm": {"fallback_model": ""},
        "online": {"providers": []},
        "voice": {"local_mic": False},
    })
    cfg.ensure_dirs()
    app = Max(cfg, with_voice=False)
    app.router = Router([InstantLLM()], [], "smart")

    async def noop(*_a, **_k):  # noqa: ANN202
        return None

    async def fake_embed(texts):  # noqa: ANN001, ANN202
        import numpy as np

        return np.ones((len(texts), 8), dtype=np.float32) / 8 ** 0.5

    app.ollama.warm = noop
    app.memory._embed = fake_embed
    app.parse_intents = noop
    app.schedule_summary = lambda _cid: None
    orig_start = app.start

    async def start() -> None:
        import asyncio

        _LOOP.append(asyncio.get_running_loop())
        await orig_start()

    app.start = start
    start_lag_watchdog(root / "loop_lag.txt")

    # one token per virtual user, written once (pairing is a CLI action, not part of the journey)
    tokens = [app.devices.add(f"vu{i}") for i in range(a.devices)]
    (root / "tokens.json").write_text(json.dumps(tokens), encoding="utf-8")
    print(f"data: {root}\ntokens: {root / 'tokens.json'}", flush=True)
    uvicorn.run(create_app(app), host="127.0.0.1", port=a.port, log_level="warning", ws_max_size=4 * 1024 * 1024)


if __name__ == "__main__":
    main()
