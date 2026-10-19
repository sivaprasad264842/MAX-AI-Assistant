"""OpenAI-compatible streaming parser (Gemini / Groq / OpenRouter) against a mocked server."""
import json

import httpx
import pytest

from llm.base import LLMError
from llm.openai_compat import OpenAICompatProvider


def sse(*chunks):
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return body.encode()


def provider(handler):
    p = OpenAICompatProvider("gemini", "https://example.test/v1", "KEY", "m")
    p.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return p


async def collect(p, **kw):
    return [e async for e in p.stream([{"role": "user", "content": "hi"}], **kw)]


async def test_text_and_streamed_tool_call():
    seen = {}

    def handler(req: httpx.Request):
        seen["body"] = json.loads(req.content)
        seen["auth"] = req.headers["authorization"]
        return httpx.Response(200, content=sse(
            {"choices": [{"delta": {"content": "Sure, "}}]},
            {"choices": [{"delta": {"content": "opening."}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "t1", "function": {"name": "open_app", "arguments": "{\"na"}}]}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "me\": \"Spotify\"}"}}]}}]},
        ))

    events = await collect(provider(handler), tools=[{"type": "function", "function": {"name": "open_app"}}])
    assert "".join(e.text for e in events if e.type == "text") == "Sure, opening."
    calls = next(e for e in events if e.type == "tool_calls").tool_calls
    assert (calls[0].id, calls[0].name, calls[0].arguments) == ("t1", "open_app", {"name": "Spotify"})
    assert seen["auth"] == "Bearer KEY" and seen["body"]["stream"] is True and seen["body"]["tools"]


async def test_messages_are_converted():
    seen = {}

    def handler(req):
        seen["msgs"] = json.loads(req.content)["messages"]
        return httpx.Response(200, content=sse({"choices": [{"delta": {"content": "ok"}}]}))

    p = provider(handler)
    msgs = [{"role": "user", "content": "look", "images": ["QUJD"]},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "a", "name": "x", "arguments": {"k": 1}}]},
            {"role": "tool", "tool_call_id": "a", "name": "x", "content": "done"}]
    _ = [e async for e in p.stream(msgs)]
    m = seen["msgs"]
    assert m[0]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert m[1]["tool_calls"][0]["function"]["arguments"] == "{\"k\": 1}"
    assert m[2] == {"role": "tool", "tool_call_id": "a", "content": "done"}


async def test_rate_limit_trips_cooldown():
    p = provider(lambda req: httpx.Response(429, headers={"retry-after": "30"}, content=b"slow down"))
    with pytest.raises(LLMError) as e:
        await collect(p)
    assert e.value.status == 429 and not p.available()


async def test_missing_key_is_unavailable():
    p = OpenAICompatProvider("groq", "https://x.test", None, "m")
    assert not p.available()
    with pytest.raises(LLMError):
        await collect(p)
