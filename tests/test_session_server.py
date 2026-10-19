"""Voice state machine and HTTP/WebSocket API, with fake models."""
import asyncio
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from core.app import Max
from core.server import create_app
from core.session import Session
from llm.router import Router
from tests.conftest import ScriptedLLM, fake_embed
from voice.vad import FRAME


class LoudVAD:
    """Speech = any frame with energy."""

    def reset(self):
        pass

    def prob(self, f):
        return 1.0 if np.abs(f).mean() > 0.01 else 0.0


class FakeWake:
    def __init__(self, ok):
        self.ok = ok

    def check(self, audio):
        return self.ok, ""


class FakeSTT:
    def __init__(self, text):
        self.text = text

    def transcribe(self, audio, prompt=None):
        return self.text


class FakeTTS:
    sample_rate = 24000

    def synth(self, text, voice=None):
        return np.ones(240, dtype=np.int16)


class FakeSink:
    sample_rate = 24000

    def __init__(self):
        self.played = []
        self.stopped = 0

    async def play(self, pcm):
        self.played.append(len(pcm))

    async def stop(self):
        self.stopped += 1

    def busy(self):
        return False


def speech(seconds):
    return (np.ones(int(16000 * seconds), dtype=np.int16) * 3000).tobytes()


def silence(seconds):
    return np.zeros(int(16000 * seconds), dtype=np.int16).tobytes()


@pytest.fixture
async def app(cfg):
    a = Max(cfg, with_voice=False)
    a.memory._embed = fake_embed

    async def no_intents(text):
        return None

    a.parse_intents = no_intents
    a.voice.vad_stream = lambda: LoudVAD()
    a.voice.tts = FakeTTS()
    yield a
    await a.ollama.close()
    a.store.close()


async def make_session(app, stt_text, wake_ok):
    app.voice.stt = FakeSTT(stt_text)
    app.voice.wake = FakeWake(wake_ok)
    events = []

    async def emit(ev):
        events.append(ev)

    sink = FakeSink()
    s = Session(app, device="t", platform="windows", emit_raw=emit, sink=sink)
    await s.set_voice_mode("handsfree")
    return s, events, sink


async def drain(s):
    for _ in range(100):
        await asyncio.sleep(0.02)
        if not s.turn_active() and not s._tasks:
            break


async def test_wake_word_then_answer_spoken(app):
    app.router = Router([ScriptedLLM(["Tokyo is the capital. It is big."])], [], "smart")
    s, events, sink = await make_session(app, "Hey Max, what's the capital of Japan?", wake_ok=True)
    await s.feed(speech(1.0))
    await s.feed(silence(1.0))
    await drain(s)
    types = [e["type"] for e in events]
    assert "user_text" in types and "assistant_end" in types
    assert next(e for e in events if e["type"] == "user_text")["text"] == "what's the capital of Japan?"
    assert len(sink.played) == 2  # two sentences streamed to TTS
    assert s.follow_until > 0
    await s.close()


async def test_no_wake_word_is_ignored(app):
    llm = ScriptedLLM(["should not answer"])
    app.router = Router([llm], [], "smart")
    s, events, sink = await make_session(app, "random chatter", wake_ok=False)
    await s.feed(speech(1.0))
    await s.feed(silence(1.0))
    await drain(s)
    assert not llm.calls and not sink.played
    await s.close()


async def test_single_pass_wake_on_gpu(app):
    app.router = Router([ScriptedLLM(["Sure."])], [], "smart")
    s, events, sink = await make_session(app, "Hey Max, what time is it", wake_ok=False)
    app.voice.wake.single_pass = True  # GPU mode: wake phrase is checked in the full transcript
    await s.feed(speech(1.0) + silence(1.0))
    await drain(s)
    assert [e["text"] for e in events if e["type"] == "user_text"] == ["what time is it"]
    app.voice.stt = FakeSTT("just people talking")
    s.follow_until = 0
    await s.feed(speech(1.0) + silence(1.0))
    await drain(s)
    assert len([e for e in events if e["type"] == "user_text"]) == 1  # no wake phrase -> ignored
    await s.close()


async def test_follow_up_needs_no_wake_word(app):
    app.router = Router([ScriptedLLM(["First.", "Second."])], [], "smart")
    s, events, sink = await make_session(app, "Hey Max, hello", wake_ok=True)
    await s.feed(speech(0.8) + silence(1.0))
    await drain(s)
    app.voice.wake = FakeWake(False)          # wake word would now fail...
    app.voice.stt = FakeSTT("and another thing")
    await s.feed(speech(0.8) + silence(1.0))  # ...but we're inside the follow-up window
    await drain(s)
    assert [e["text"] for e in events if e["type"] == "user_text"] == ["hello", "and another thing"]
    await s.close()


async def test_spoken_confirmation(app):
    app.router = Router([ScriptedLLM([{"text": "", "tools": [("set_mode", {"mode": "online"})]}, "Done."])], [], "smart")
    # set_mode is safe; patch a risky tool via the registry to exercise the confirm path
    from tools.registry import CONFIRM, Tool, params

    ran = []

    async def wipe(ctx=None):
        ran.append(True)
        return "wiped"

    app.registry.tools["wipe"] = Tool("wipe", "wipe", params(), wipe, risk=CONFIRM, os=("win32", "linux", "darwin"))
    app.router = Router([ScriptedLLM([{"text": "", "tools": [("wipe", {})]}, "All clean."])], [], "smart")
    s, events, sink = await make_session(app, "Hey Max, wipe it", wake_ok=True)
    await s.feed(speech(0.8) + silence(1.0))
    for _ in range(50):
        await asyncio.sleep(0.02)
        if s.confirm_id:
            break
    assert s.confirm_id and any(e["type"] == "confirm_request" for e in events)
    app.voice.stt = FakeSTT("yes, confirm")
    await s.feed(speech(0.6) + silence(1.0))
    await drain(s)
    assert ran == [True]
    assert any(e["type"] == "confirm_resolved" and e["approved"] for e in events)
    await s.close()


def test_http_and_websocket(cfg, monkeypatch):
    app = Max(cfg, with_voice=False)
    app.router = Router([ScriptedLLM(["Hi from MAX."])], [], "smart")
    app.memory._embed = fake_embed

    async def no_intents(text):
        return None

    app.parse_intents = no_intents

    async def no_warm(*a, **k):
        return None

    monkeypatch.setattr(app.ollama, "warm", no_warm)
    tok = app.devices.add("phone")
    with TestClient(create_app(app)) as client:
        assert client.get("/api/health").json() == {"ok": True}
        assert client.get("/api/me").status_code == 401
        h = {"Authorization": f"Bearer {tok}"}
        assert client.get("/api/me", headers=h).json()["device"] == "phone"
        assert client.get("/media/../../secret", headers=h).status_code == 404
        assert client.get("/").status_code == 200  # PWA
        with client.websocket_connect(f"/ws?token={tok}") as ws:
            assert json.loads(ws.receive_text())["type"] == "ready"
            ws.send_text(json.dumps({"type": "hello", "platform": "android"}))
            ws.send_text(json.dumps({"type": "chat", "text": "hello"}))
            got = []
            while True:
                ev = json.loads(ws.receive_text())
                got.append(ev)
                if ev["type"] == "assistant_end":
                    break
            assert got[-1]["text"] == "Hi from MAX."
            assert any(e["type"] == "conversation" for e in got)
        convs = client.get("/api/conversations", headers=h).json()
        assert convs and convs[0]["title"] == "hello"
        msgs = client.get(f"/api/conversations/{convs[0]['id']}/messages", headers=h).json()
        assert [m["role"] for m in msgs] == ["user", "assistant"]
        r = client.post("/api/memory", headers=h, json={"text": "User owns a cat"})
        assert "Remembered" in r.json()["message"]
        assert client.get("/api/memory", headers=h).json()[0]["text"] == "User owns a cat"
    with pytest.raises(Exception):
        with TestClient(create_app(Max(cfg, with_voice=False))) as c2:
            with c2.websocket_connect("/ws?token=bad") as ws:
                ws.receive_text()


_ = FRAME
