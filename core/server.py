"""FastAPI server: REST API, WebSocket (chat + audio), media files and the PWA."""
from __future__ import annotations

import asyncio
import io
import json
import logging
import mimetypes
import time
from contextlib import asynccontextmanager
from typing import Any

import numpy as np
from fastapi import Depends, FastAPI, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from core.app import Max
from core.config import PROJECT_ROOT
from core.session import Session

log = logging.getLogger("max.server")

# Windows' registry often maps .js to text/plain, which browsers refuse to run as a module.
for _ext, _type in ((".js", "text/javascript"), (".mjs", "text/javascript"), (".css", "text/css"),
                    (".webmanifest", "application/manifest+json"), (".svg", "image/svg+xml"),
                    (".png", "image/png"), (".json", "application/json")):
    mimetypes.add_type(_type, _ext)
PWA_DIR = PROJECT_ROOT / "clients" / "pwa"
PLATFORMS = {"android", "ios", "windows", "mac", "linux", "other"}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob: data:; "
       "media-src 'self' blob:; connect-src 'self' ws: wss:; worker-src 'self'; manifest-src 'self'; "
       "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
MAX_UPLOAD = 25 * 1024 * 1024


def origin_ok(origin: str | None, host: str | None) -> bool:
    """Browsers always send Origin on WebSockets. Refuse other sites (cross-site WebSocket hijacking)."""
    if not origin:
        return True  # non-browser client (CLI, tests); it still needs a device token
    from urllib.parse import urlsplit

    o = urlsplit(origin)
    return bool(host) and o.netloc.lower() == host.lower() and o.scheme in ("http", "https")


# Request bodies live at module level so FastAPI can resolve their (string) annotations.
class ModeBody(BaseModel):
    mode: str


class RenameBody(BaseModel):
    title: str


class FactBody(BaseModel):
    text: str


class ImageBody(BaseModel):
    prompt: str
    negative: str = ""
    preset: str = "fast"
    aspect: str = "1:1"
    seed: int = 0
    count: int = 1
    provider: str = "auto"
    enhance: bool | None = None


class EnhanceBody(BaseModel):
    prompt: str
    preset: str = "fast"


class VariationBody(BaseModel):
    provider: str = "auto"
    prompt: str = ""


class WSSink:
    """Sends TTS audio to a browser client; estimates when playback ends for barge-in logic."""

    sample_rate = 24000

    def __init__(self, send_bytes, send_json) -> None:  # noqa: ANN001
        self._send_bytes = send_bytes
        self._send_json = send_json
        self._until = 0.0

    async def play(self, pcm: np.ndarray) -> None:
        now = time.monotonic()
        self._until = max(self._until, now + 0.12) + pcm.size / self.sample_rate
        await self._send_bytes(pcm.astype("<i2").tobytes())

    async def stop(self) -> None:
        self._until = 0.0
        await self._send_json({"type": "stop_audio"})

    def busy(self) -> bool:
        return time.monotonic() < self._until + 0.2


_BASE_HEADERS = [(b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"no-referrer"),
                 (b"x-frame-options", b"DENY"), (b"cross-origin-opener-policy", b"same-origin"),
                 (b"permissions-policy", b"camera=(self), microphone=(self), geolocation=(), payment=()")]


def _revalidate(path: str) -> bool:
    """App-shell files (html/js/css/manifest/icons) must be revalidated on every load, or browsers cache them
    heuristically and phones keep running an old app.js after MAX is updated. ETags make that a cheap 304."""
    return not path.startswith(("/api/", "/media/", "/ws"))


class SecurityHeaders:
    """Plain ASGI middleware (Starlette's BaseHTTPMiddleware costs a task + stream per request)."""

    def __init__(self, app) -> None:  # noqa: ANN001
        self.app = app

    async def __call__(self, scope, receive, send) -> None:  # noqa: ANN001
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")

        async def send_with_headers(msg) -> None:  # noqa: ANN001
            if msg["type"] == "http.response.start":
                headers = [(k, v) for k, v in msg.get("headers", [])
                           if not (_revalidate(path) and k.lower() == b"cache-control")]
                have = {k.lower() for k, _ in headers}
                headers += [(k, v) for k, v in _BASE_HEADERS if k not in have]
                ctype = next((v for k, v in headers if k.lower() == b"content-type"), b"")
                if ctype.startswith(b"text/html") and b"content-security-policy" not in have:
                    # Scripts/styles only from this origin: an escaping bug in md.js could not run injected code.
                    headers.append((b"content-security-policy", CSP.encode()))
                if _revalidate(path):
                    headers.append((b"cache-control", b"no-cache"))
                msg = {**msg, "headers": headers}
            await send(msg)

        await self.app(scope, receive, send_with_headers)


def _token_from(request: Request | WebSocket) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.query_params.get("token") or request.cookies.get("max_token")


def create_app(app: Max) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI):  # noqa: ANN202
        await app.start()
        try:
            yield
        finally:
            await app.stop()

    api = FastAPI(title="MAX", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    def device(request: Request) -> str:
        name = app.devices.verify(_token_from(request))
        if name is None:
            log.warning("401 %s %s", request.method, request.url.path)
            raise HTTPException(401, "invalid or missing device token")
        return name

    api.add_middleware(SecurityHeaders)

    # ---- status ----------------------------------------------------------
    @api.get("/api/health")
    async def health() -> dict[str, Any]:
        return {"ok": True}

    @api.get("/api/me")
    async def me(dev: str = Depends(device)) -> dict[str, Any]:
        return {
            "device": dev, "mode": app.state.mode, "profile": app.profile.name, "llm": app.profile.llm,
            "online_providers": [c.name for c in app.cloud if c.api_key],
            "voice": {"ready": app.voice.ready.is_set(), "stt": app.voice.stt is not None,
                      "tts": app.voice.tts is not None, "errors": app.voice.errors},
            "local_mic": app.local_session is not None,
        }

    @api.post("/api/mode")
    async def set_mode(body: ModeBody, _: str = Depends(device)) -> dict[str, Any]:
        msg = await app.set_mode(body.mode)
        return {"mode": app.state.mode, "message": msg}

    # ---- conversations ---------------------------------------------------
    @api.get("/api/conversations")
    async def conversations(_: str = Depends(device)) -> list[dict[str, Any]]:
        return app.store.list_conversations(100)

    @api.post("/api/conversations")
    async def new_conversation(dev: str = Depends(device)) -> dict[str, Any]:
        cid = app.store.create_conversation(device=dev)
        return app.store.get_conversation(cid) or {}

    @api.get("/api/conversations/{cid}/messages")
    async def messages(cid: str, _: str = Depends(device)) -> list[dict[str, Any]]:
        if not app.store.get_conversation(cid):
            raise HTTPException(404, "no such conversation")
        return [{"id": m.id, "role": m.role, "content": m.content, "created": m.created, "meta": m.meta}
                for m in app.store.get_messages(cid) if m.role in ("user", "assistant")]

    @api.patch("/api/conversations/{cid}")
    async def rename(cid: str, body: RenameBody, _: str = Depends(device)) -> dict[str, Any]:
        app.store.rename_conversation(cid, body.title.strip() or "Chat")
        return {"ok": True}

    @api.delete("/api/conversations/{cid}")
    async def delete_conversation(cid: str, _: str = Depends(device)) -> dict[str, Any]:
        return {"ok": app.store.delete_conversation(cid)}

    # ---- memory ----------------------------------------------------------
    @api.get("/api/memory")
    async def memory(_: str = Depends(device)) -> list[dict[str, Any]]:
        return [{"id": f.id, "text": f.text, "created": f.created} for f in app.store.list_memories("fact")]

    @api.post("/api/memory")
    async def add_fact(body: FactBody, _: str = Depends(device)) -> dict[str, Any]:
        return {"message": await app.memory.remember(body.text)}

    @api.delete("/api/memory/{mid}")
    async def delete_fact(mid: int, _: str = Depends(device)) -> dict[str, Any]:
        return {"ok": app.store.delete_memory(mid)}

    # ---- media -----------------------------------------------------------
    @api.get("/api/gallery")
    async def gallery(_: str = Depends(device)) -> list[dict[str, Any]]:
        return app.jobs.list_images()

    @api.delete("/api/gallery/{name}")
    async def delete_image(name: str, _: str = Depends(device)) -> dict[str, Any]:
        return {"ok": app.jobs.delete_image(name)}

    @api.get("/api/images/options")
    async def image_options(_: str = Depends(device)) -> dict[str, Any]:
        from gen.jobs import ASPECTS, PRESETS

        return {"presets": list(PRESETS), "aspects": list(ASPECTS), "providers": app.images.status(),
                "provider_choices": ["auto", "local", "cloud"], "mode": app.state.mode,
                "cloud_requires_online": app.cfg.images.cloud_requires_online,
                "max_batch": app.cfg.images.max_batch, "enhance_default": app.cfg.images.enhance_default}

    async def _submit(dev: str, **kw: Any) -> dict[str, Any]:
        from gen.types import ContentBlocked

        try:
            if kw.get("prompt"):
                await app.images.check(kw["prompt"])
            job = await app.jobs.submit(device=dev, **kw)
        except ContentBlocked as e:
            raise HTTPException(400, str(e)) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return job.public()

    @api.post("/api/images/enhance")
    async def enhance(body: EnhanceBody, _: str = Depends(device)) -> dict[str, Any]:
        """Preview the enhanced prompt without generating."""
        from gen.types import ContentBlocked

        try:
            await app.images.check(body.prompt)
            out = await app.enhance_prompt(body.prompt[:2000], body.preset)
            if out:
                await app.images.check(out["prompt"])
        except ContentBlocked as e:
            raise HTTPException(400, str(e)) from e
        return out or {"prompt": body.prompt, "negative": "", "original": body.prompt, "unchanged": True}

    @api.post("/api/images/generate")
    async def generate_image(body: ImageBody, dev: str = Depends(device)) -> dict[str, Any]:
        return await _submit(dev, prompt=body.prompt[:2000], negative=body.negative[:1000], preset=body.preset,
                             aspect=body.aspect, seed=body.seed, count=body.count, provider=body.provider,
                             enhance=body.enhance)

    def _gallery_file(name: str):  # noqa: ANN202
        p = app.jobs.find_image(name)
        if p is None or p.name != name.split("/")[-1]:
            raise HTTPException(404, "no such image")
        return p

    @api.post("/api/images/{name}/variation")
    async def variation(name: str, body: VariationBody, dev: str = Depends(device)) -> dict[str, Any]:
        return await _submit(dev, prompt=body.prompt[:2000], kind="variation", source=_gallery_file(name),
                             provider=body.provider)

    @api.post("/api/images/{name}/upscale")
    async def upscale(name: str, dev: str = Depends(device)) -> dict[str, Any]:
        return await _submit(dev, prompt="", kind="upscale", source=_gallery_file(name), provider="local")

    @api.post("/api/jobs/{job_id}/cancel")
    async def cancel_job(job_id: str, _: str = Depends(device)) -> dict[str, Any]:
        return {"ok": app.jobs.cancel(job_id)}

    @api.get("/api/jobs")
    async def jobs(_: str = Depends(device)) -> list[dict[str, Any]]:
        return [j.public() for j in sorted(app.jobs.jobs.values(), key=lambda j: j.created, reverse=True)[:30]]

    @api.post("/api/upload")
    async def upload(file: UploadFile, _: str = Depends(device)) -> dict[str, Any]:
        from PIL import Image, UnidentifiedImageError

        data = await file.read(MAX_UPLOAD + 1)
        if len(data) > MAX_UPLOAD:
            raise HTTPException(413, "image too large (max 25 MB)")
        try:
            img = Image.open(io.BytesIO(data))
            img.thumbnail((1536, 1536))
            name = f"{time.strftime('%Y%m%d_%H%M%S')}_upload.png"
            img.convert("RGB").save(app.jobs.images_dir / name)
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError) as e:
            raise HTTPException(400, "not an image (or too many pixels)") from e
        (app.jobs.images_dir / name).with_suffix(".json").write_text(json.dumps({"prompt": "uploaded photo"}),
                                                                      encoding="utf-8")
        return {"file": name, "url": f"/media/images/{name}"}

    @api.get("/api/audit")
    async def audit(n: int = 50, _: str = Depends(device)) -> list[dict[str, Any]]:
        return app.registry.audit.tail(max(1, min(n, 500))) if app.registry.audit else []

    @api.get("/media/{path:path}")
    async def media(path: str, _: str = Depends(device)) -> FileResponse:
        root = app.cfg.media_dir.resolve()
        p = (root / path).resolve()
        if root not in p.parents or not p.is_file():
            raise HTTPException(404, "not found")
        return FileResponse(p, headers={"Cache-Control": "private, max-age=86400"})

    # ---- websocket -------------------------------------------------------
    @api.websocket("/ws")
    async def ws_endpoint(ws: WebSocket) -> None:
        if not origin_ok(ws.headers.get("origin"), ws.headers.get("host")):
            log.warning("websocket refused: foreign origin %s", ws.headers.get("origin"))
            await ws.close(code=4403)
            return
        dev = app.devices.verify(_token_from(ws))
        if dev is None:
            log.warning("websocket refused: bad device token from %s", ws.client.host if ws.client else "?")
            await ws.close(code=4401)
            return
        await ws.accept()
        lock = asyncio.Lock()

        async def send_json(msg: dict[str, Any]) -> None:
            async with lock:
                await ws.send_text(json.dumps(msg, default=str))

        async def send_bytes(b: bytes) -> None:
            async with lock:
                await ws.send_bytes(b)

        session = Session(app, device=dev, platform="other", emit_raw=send_json, sink=WSSink(send_bytes, send_json))
        app.hub.clients.add(session)
        log.info("device connected: %s", dev)
        try:
            await send_json({"type": "ready", "device": dev, "mode": app.state.mode, "profile": app.profile.name,
                             "audio_rate": WSSink.sample_rate, "voice_ready": app.voice.ready.is_set()})
            while True:
                msg = await ws.receive()
                if msg["type"] == "websocket.disconnect":
                    break
                if msg.get("bytes") is not None:
                    await session.feed(msg["bytes"])
                    continue
                if msg.get("text") is None:
                    continue
                try:
                    data = json.loads(msg["text"])
                except json.JSONDecodeError:
                    continue
                await _handle(session, data, send_json)
        except WebSocketDisconnect:
            pass
        except RuntimeError as e:  # receive after close
            log.debug("ws closed: %s", e)
        finally:
            app.hub.clients.discard(session)
            await session.close()
            log.info("device disconnected: %s", dev)

    async def _handle(session: Session, data: dict[str, Any], send_json) -> None:  # noqa: ANN001
        t = data.get("type")
        if t == "hello":
            plat = str(data.get("platform", "other")).lower()
            session.platform = plat if plat in PLATFORMS else "other"
            session.speak_text_replies = bool(data.get("speak_replies", False))
            cid = data.get("conversation_id")
            session.conv_id = cid if cid and app.store.get_conversation(cid) else None
        elif t == "select_conversation":
            cid = data.get("id")
            session.conv_id = cid if cid and app.store.get_conversation(cid) else None
        elif t == "chat":
            cid = data.get("conversation_id")
            if cid and app.store.get_conversation(cid):
                session.conv_id = cid
            await session.text_turn(str(data.get("text", ""))[:8000], data.get("speak"))
        elif t == "confirm":
            app.resolve_confirm(str(data.get("id", "")), bool(data.get("approved")))
        elif t == "cancel":
            await session.interrupt()
            if session.turn_active():
                session.turn.cancel()  # type: ignore[union-attr]
        elif t == "voice":
            if session.app.voice.stt is None:
                await send_json({"type": "notice", "text": "Voice isn't ready yet (models still loading or missing).",
                                 "level": "warn"})
                await send_json({"type": "mic", "open": False})
                return
            await session.set_voice_mode(str(data.get("mode", "off")))
        elif t == "ptt_end":
            await session.ptt_end()
        elif t == "speak_replies":
            session.speak_text_replies = bool(data.get("on"))
        elif t == "set_mode":
            await app.set_mode(str(data.get("mode", "")))
        elif t == "cancel_job":
            app.jobs.cancel(str(data.get("id", "")))
        elif t == "ping":
            await send_json({"type": "pong"})

    # ---- PWA (static, no secrets inside) --------------------------------
    if PWA_DIR.exists():  # html=True serves index.html at "/" (with ETag / 304 support)
        api.mount("/", StaticFiles(directory=str(PWA_DIR), html=True), name="pwa")

    @api.exception_handler(404)
    async def not_found(_: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse({"detail": getattr(exc, "detail", "not found")}, status_code=404)

    return api


def check_port_free(host: str, port: int) -> bool:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False
