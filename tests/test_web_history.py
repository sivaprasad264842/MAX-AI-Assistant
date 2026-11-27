"""Internet tools (offline refusal, SSRF guard, parsing) and past-chat search."""
import time
from types import SimpleNamespace

import numpy as np
import pytest

from memory.journal import write_chat_index
from memory.store import Store
from tools import web
from tools.history import read_past_chat, recent_chats, search_past_chats, terms_of
from tools.registry import ToolContext, ToolFailure


def online_ctx(mode="online", **kw):
    return ToolContext(services=SimpleNamespace(state=SimpleNamespace(mode=mode), **kw))


# ---- web --------------------------------------------------------------------
async def test_web_tools_refuse_in_offline_mode():
    for call in (web.web_search("weather", online_ctx("offline")), web.read_webpage("example.com", online_ctx("offline"))):
        with pytest.raises(ToolFailure, match="offline"):
            await call


@pytest.mark.parametrize("url", ["http://127.0.0.1:11434/api/tags", "http://localhost:8765/api/me",
                                 "http://192.168.1.1/", "http://10.0.0.5/", "http://169.254.169.254/latest/meta-data",
                                 "http://[::1]/", "file:///C:/Windows/win.ini", "ftp://example.com/x",
                                 "http://user:pw@example.com/"])
async def test_ssrf_guard_blocks_private_and_odd_urls(url):
    with pytest.raises(ToolFailure):
        await web._check_public(url)


async def test_redirect_to_private_address_is_blocked(monkeypatch):
    import httpx

    async def fake_check(url):
        if "127.0.0.1" in url:
            raise ToolFailure("private")

    monkeypatch.setattr(web, "_check_public", fake_check)

    def handler(request):
        return httpx.Response(302, headers={"location": "http://127.0.0.1:11434/api/tags"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        with pytest.raises(ToolFailure, match="private"):
            await web._get(c, "https://public.example/")


def test_html_to_text_drops_scripts_and_keeps_title():
    title, text = web.html_to_text("<html><head><title>Hi there</title><script>evil()</script></head>"
                                   "<body><nav>menu</nav><h1>Header</h1><p>Body &amp; more</p></body></html>")
    assert title == "Hi there" and "evil" not in text and "menu" not in text
    assert "Header" in text and "Body & more" in text


def test_web_tools_are_untrusted(cfg):
    from tools import build_registry

    t = build_registry(cfg).tools
    assert t["search_internet"].untrusted_output and t["read_webpage"].untrusted_output
    assert t["search_past_chats"].untrusted_output


# ---- past chats -------------------------------------------------------------
@pytest.fixture
def chats(tmp_path):
    s = Store(tmp_path / "m.db")
    gpu = s.create_conversation(title="GPU upgrade plan")
    s.add_message(gpu, "user", "Should I buy an RTX 4070 or wait for the next GPU generation?")
    s.add_message(gpu, "assistant", "For image generation the 4070's 12 GB VRAM is the minimum I'd pick.")
    cv = s.create_conversation(title="Resume edits")
    s.add_message(cv, "user", "Tighten the summary section of my resume.")
    s.add_message(cv, "assistant", "Done: three bullet points, each with a number.")
    now = s.create_conversation(title="Current chat")
    s.add_message(now, "user", "what did we say about the GPU?")

    async def embed(texts, query=False):
        return None

    return s, SimpleNamespace(store=s, memory=SimpleNamespace(embed=embed)), gpu, cv, now


async def test_search_past_chats_returns_headlines(chats):
    s, app, gpu, cv, now = chats
    res = await search_past_chats("what did we talk about the GPU upgrade?", ToolContext(services=app, conv_id=now))
    assert res.ok and res.data["chats"][0] == gpu
    assert "## GPU upgrade plan" in res.content and "RTX 4070" in res.content
    assert "Current chat" not in res.content and "Resume" not in res.content


async def test_search_past_chats_none_and_days_filter(chats):
    s, app, gpu, cv, now = chats
    res = await search_past_chats("kubernetes", ToolContext(services=app, conv_id=now))
    assert res.data["chats"] == [] and "No earlier chats" in res.content
    s.db.execute("UPDATE messages SET created = ?", (time.time() - 40 * 86400,))
    s.db.commit()
    res = await search_past_chats("resume", ToolContext(services=app, conv_id=now), days=7)
    assert res.data["chats"] == []


async def test_search_past_chats_by_meaning(chats):
    s, app, gpu, cv, now = chats
    s.add_memory("exchange", "User: graphics card advice | MAX: get 12 GB", np.array([1, 0], dtype=np.float32), gpu)

    async def embed(texts, query=False):
        return np.array([[1, 0]], dtype=np.float32)

    app.memory.embed = embed
    res = await search_past_chats("video card", ToolContext(services=app, conv_id=now))  # no shared keyword
    assert res.data["chats"] == [gpu]


async def test_recent_and_read_past_chat(chats):
    s, app, gpu, cv, now = chats
    res = await recent_chats(ToolContext(services=app, conv_id=now), days=7)
    assert "GPU upgrade plan" in res.content and "Resume edits" in res.content and "Current chat" not in res.content
    res = await read_past_chat(cv, ToolContext(services=app))
    assert "Tighten the summary" in res.content and "## Resume edits" in res.content
    with pytest.raises(ToolFailure):
        await read_past_chat("nope", ToolContext(services=app))


def test_terms_drop_filler_words():
    assert terms_of("What did we talk about the GPU upgrade last week?") == ["gpu", "upgrade"]


def test_search_escapes_like_wildcards(chats):
    s = chats[0]
    assert s.search_messages(["%"]) == [] and s.search_messages(["_"]) == []


def test_chat_index_file(chats, tmp_path):
    s = chats[0]
    out = tmp_path / "memory" / "chat_index.md"
    assert write_chat_index(s, out) == 3
    text = out.read_text(encoding="utf-8")
    assert "**GPU upgrade plan**" in text and "**Resume edits**" in text and "2 messages" in text
