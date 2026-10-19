"""ComfyUI client + LOCAL provider against a fake ComfyUI speaking the real HTTP + websocket protocol."""
import asyncio
import io
import socket

import pytest
import uvicorn
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import Response
from PIL import Image

from core.config import ImageModel, ImagesCfg, Profile
from gen.comfy import Comfy, ComfyError
from gen.providers.local import LocalComfyProvider
from gen.types import GenRequest, ProviderError

NODES = ["CheckpointLoaderSimple", "LoraLoader", "CLIPTextEncode", "CLIPSetLastLayer", "EmptyLatentImage",
         "KSampler", "VAEDecode", "VAEDecodeTiled", "SaveImage", "LatentUpscaleBy", "LoadImage", "VAEEncode",
         "VAEEncodeTiled", "ImageScale", "UpscaleModelLoader", "ImageUpscaleWithModel"]


def png_bytes(w=512, h=512):
    b = io.BytesIO()
    Image.new("RGB", (w, h), "green").save(b, "PNG")
    return b.getvalue()


class FakeComfy:
    """mode: ok | oom | slow"""

    def __init__(self):
        self.mode = "ok"
        self.sockets: list[WebSocket] = []
        self.history = {}
        self.interrupted = []
        self.prompts = []
        app = FastAPI()

        @app.get("/system_stats")
        async def stats():
            return {"system": {}}

        @app.get("/object_info")
        async def info():
            return {n: {"input": {"required": {}}} for n in NODES}

        @app.post("/prompt")
        async def prompt(req: Request):
            body = await req.json()
            pid = f"p{len(self.prompts)}"
            self.prompts.append(body["prompt"])
            asyncio.create_task(self.run(pid, body["prompt"]))
            return {"prompt_id": pid}

        @app.get("/history/{pid}")
        async def history(pid: str):
            return {pid: self.history[pid]} if pid in self.history else {}

        @app.get("/view")
        async def view(filename: str):
            return Response(png_bytes(), media_type="image/png")

        @app.post("/interrupt")
        async def interrupt(req: Request):
            self.interrupted.append((await req.json()).get("prompt_id"))
            self.mode = "interrupted"
            return {}

        @app.post("/queue")
        async def queue():
            return {}

        @app.post("/free")
        async def free():
            return {}

        @app.post("/upload/image")
        async def upload():
            return {"name": "up.png", "subfolder": ""}

        @app.websocket("/ws")
        async def ws(sock: WebSocket):
            await sock.accept()
            self.sockets.append(sock)
            try:
                while True:
                    await sock.receive_text()
            except Exception:  # noqa: BLE001
                pass

        self.app = app

    async def send(self, msg):
        for s in list(self.sockets):
            await s.send_json(msg)

    async def run(self, pid, wf):
        await asyncio.sleep(0.05)
        samplers = [k for k, n in wf.items() if n["class_type"] == "KSampler"]
        await self.send({"type": "execution_start", "data": {"prompt_id": pid}})
        for k in samplers:
            await self.send({"type": "executing", "data": {"node": k, "prompt_id": pid}})
            for v in range(1, 5):
                if self.mode == "interrupted":
                    await self.send({"type": "execution_interrupted", "data": {"prompt_id": pid}})
                    return
                await asyncio.sleep(0.3 if self.mode == "slow" else 0.01)
                await self.send({"type": "progress", "data": {"value": v, "max": 4, "prompt_id": pid, "node": k}})
            if self.mode == "die":   # ComfyUI process killed mid-image: sockets drop, HTTP refuses
                for sock in list(self.sockets):
                    await sock.close(code=1011)
                self.sockets.clear()
                return
            if self.mode == "oom":
                await self.send({"type": "execution_error", "data": {
                    "prompt_id": pid, "exception_type": "torch.OutOfMemoryError",
                    "exception_message": "CUDA out of memory. Tried to allocate 20.00 MiB"}})
                return
        self.history[pid] = {"status": {"completed": True, "status_str": "success"},
                             "outputs": {"7": {"images": [{"filename": "a.png", "subfolder": "", "type": "output"}]}}}
        await self.send({"type": "executing", "data": {"node": None, "prompt_id": pid}})


@pytest.fixture
async def fake_comfy():
    fc = FakeComfy()
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    server = uvicorn.Server(uvicorn.Config(fc.app, host="127.0.0.1", port=port, log_level="error", lifespan="off"))
    task = asyncio.create_task(server.serve())
    for _ in range(100):
        if server.started:
            break
        await asyncio.sleep(0.02)
    fc.url = f"http://127.0.0.1:{port}"
    yield fc
    server.should_exit = True
    await task


def client(fc, tmp_path):
    c = Comfy(fc.url, tmp_path, [], tmp_path, idle_min=3)
    return c


WF = {"5": {"class_type": "KSampler", "inputs": {}}, "9": {"class_type": "KSampler", "inputs": {}},
      "7": {"class_type": "SaveImage", "inputs": {}}}


async def test_progress_over_websocket(fake_comfy, tmp_path):
    c = client(fake_comfy, tmp_path)
    seen = []

    async def prog(f, s):
        seen.append((f, s))
    imgs = await c.execute(dict(WF), prog, timeout=10)
    assert imgs and imgs[0][:4] == b"\x89PNG"
    fracs = [f for f, s in seen if s.startswith("step")]
    assert fracs == sorted(fracs) and 0.4 <= fracs[3] <= 0.55 and fracs[-1] > 0.9  # 2 sampler passes
    assert any("pass 2/2" in s for _, s in seen)
    await c.http.aclose()


async def test_oom_is_classified(fake_comfy, tmp_path):
    fake_comfy.mode = "oom"
    c = client(fake_comfy, tmp_path)
    with pytest.raises(ComfyError) as e:
        await c.execute(dict(WF), timeout=10)
    assert e.value.kind == "oom"
    await c.http.aclose()


async def test_cancel_interrupts_comfy(fake_comfy, tmp_path):
    fake_comfy.mode = "slow"
    c = client(fake_comfy, tmp_path)
    t = asyncio.create_task(c.execute(dict(WF), timeout=10))
    await asyncio.sleep(0.4)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
    assert fake_comfy.interrupted == ["p0"]
    await c.http.aclose()


async def test_timeout_interrupts_and_says_so(fake_comfy, tmp_path):
    fake_comfy.mode = "slow"
    c = client(fake_comfy, tmp_path)
    with pytest.raises(ComfyError) as e:
        await c.execute(dict(WF), timeout=0.5)
    assert e.value.kind == "timeout" and fake_comfy.interrupted
    await c.http.aclose()


async def test_local_provider_end_to_end(fake_comfy, tmp_path, monkeypatch):
    comfy_dir = tmp_path / "comfy"
    (comfy_dir / "models" / "checkpoints").mkdir(parents=True)
    (comfy_dir / "models" / "checkpoints" / "ds.safetensors").write_bytes(b"x")
    c = Comfy(fake_comfy.url, comfy_dir, [], tmp_path, idle_min=3)
    monkeypatch.setattr(Comfy, "installed", lambda self: True)
    cfg = ImagesCfg(models={"ds": ImageModel(file="ds.safetensors", sampler="lcm", steps=6, native=512)})
    freed = []

    async def before():
        freed.append(1)
    p = LocalComfyProvider(c, cfg, Profile(name="t", image="ds"), comfy_dir, before_gpu=before)
    async def prog(f, s): pass
    r = await p.generate(GenRequest("a fox", width=640, height=384, seed=9, preset="quality"), prog)
    sent = fake_comfy.prompts[-1]
    assert r.provider == "local" and r.seed == 9 and r.width == 512 and freed
    assert sent["5"]["inputs"]["seed"] == 9 and sent["4"]["inputs"]["width"] == 640
    assert sent["9"]["class_type"] == "KSampler" and sent["8"]["class_type"] == "LatentUpscaleBy"  # hi-res pass
    # missing checkpoint -> not_configured (falls back), with the fix in the message
    cfg.models["ds"].file = "nope.safetensors"
    with pytest.raises(ProviderError) as e:
        await p.generate(GenRequest("a fox"), prog)
    assert e.value.kind == "not_configured" and "max download" in e.value.message
    await c.http.aclose()


async def test_comfy_dying_mid_image_is_a_crash_not_a_traceback(fake_comfy, tmp_path):
    """Found by killing a real ComfyUI mid-job: the closed websocket used to escape as ConnectionClosedError."""
    fake_comfy.mode = "die"
    c = client(fake_comfy, tmp_path)
    with pytest.raises(ComfyError) as e:
        await c.execute(dict(WF), timeout=10)
    assert e.value.kind == "crashed"
    await c.http.aclose()
