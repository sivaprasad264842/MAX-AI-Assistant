"""Cloud LLMs through OpenAI-compatible endpoints (Gemini, Groq, OpenRouter free tiers)."""
from __future__ import annotations

import json
import logging
import uuid
from typing import Any, AsyncIterator

import httpx

from llm.base import Cooldown, LLMError, LLMEvent, ThinkFilter, ToolCall

log = logging.getLogger("max.cloud")


def _to_openai(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for m in messages:
        role = m["role"]
        if role == "tool":
            out.append({"role": "tool", "tool_call_id": m.get("tool_call_id", ""), "content": m.get("content") or ""})
            continue
        msg: dict[str, Any] = {"role": role}
        if m.get("images"):
            parts: list[dict[str, Any]] = [{"type": "text", "text": m.get("content") or ""}]
            for img in m["images"]:
                parts.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img}"}})
            msg["content"] = parts
        else:
            msg["content"] = m.get("content") or ""
        if role == "assistant" and m.get("tool_calls"):
            msg["tool_calls"] = [
                {"id": tc["id"], "type": "function",
                 "function": {"name": tc["name"], "arguments": json.dumps(tc["arguments"])}}
                for tc in m["tool_calls"]
            ]
        out.append(msg)
    return out


def _retry_after(r: httpx.Response) -> float:
    try:
        return max(5.0, float(r.headers.get("retry-after", "60")))
    except ValueError:
        return 60.0


class OpenAICompatProvider:
    is_local = False

    def __init__(self, name: str, base_url: str, api_key: str | None, model: str,
                 extra: dict[str, Any] | None = None, timeout: float = 90) -> None:
        self.name = name
        self.base = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.extra = extra or {}
        self.cooldown = Cooldown()
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=8))

    async def close(self) -> None:
        await self.http.aclose()

    def available(self) -> bool:
        return bool(self.api_key) and not self.cooldown.active()

    async def stream(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None,
                     temperature: float = 0.6) -> AsyncIterator[LLMEvent]:
        if not self.api_key:
            raise LLMError(f"{self.name}: no API key", retryable=False)
        body: dict[str, Any] = {"model": self.model, "messages": _to_openai(messages), "stream": True,
                                "temperature": temperature, **self.extra}
        if tools:
            body["tools"] = tools
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        if self.name == "openrouter":
            headers["X-Title"] = "MAX"
        think = ThinkFilter()
        acc: dict[int, dict[str, Any]] = {}
        try:
            async with self.http.stream("POST", f"{self.base}/chat/completions", json=body, headers=headers) as r:
                if r.status_code != 200:
                    text = (await r.aread()).decode("utf-8", "replace")[:300]
                    if r.status_code == 429:
                        ra = _retry_after(r)
                        self.cooldown.trip(ra, "rate limited")
                        raise LLMError(f"{self.name} rate limited", status=429, retry_after=ra)
                    if r.status_code in (401, 403):
                        self.cooldown.trip(3600, "auth failed")
                        raise LLMError(f"{self.name}: key rejected ({r.status_code})", retryable=False, status=r.status_code)
                    if r.status_code in (400, 404):
                        self.cooldown.trip(600, f"bad request: {text}")
                        raise LLMError(f"{self.name} {r.status_code}: {text}", retryable=False, status=r.status_code)
                    self.cooldown.trip(30, f"http {r.status_code}")
                    raise LLMError(f"{self.name} {r.status_code}: {text}", status=r.status_code)
                async for line in r.aiter_lines():
                    line = line.strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if chunk.get("error"):
                        raise LLMError(f"{self.name}: {chunk['error']}")
                    for choice in chunk.get("choices") or []:
                        delta = choice.get("delta") or {}
                        if delta.get("content"):
                            t = think.feed(delta["content"])
                            if t:
                                yield LLMEvent("text", text=t)
                        for pos, tc in enumerate(delta.get("tool_calls") or []):
                            idx = tc.get("index")
                            if idx is None:  # some providers omit index; a new id means a new call
                                known = {a["id"]: i for i, a in acc.items()}
                                idx = known.get(tc.get("id"), len(acc) if tc.get("id") else pos)
                            slot = acc.setdefault(idx, {"id": "", "name": "", "args": ""})
                            if tc.get("id"):
                                slot["id"] = tc["id"]
                            fn = tc.get("function") or {}
                            if fn.get("name") and not slot["name"]:
                                slot["name"] = fn["name"]
                            if fn.get("arguments"):
                                a = fn["arguments"]
                                slot["args"] += a if isinstance(a, str) else json.dumps(a)
        except httpx.HTTPError as e:
            self.cooldown.trip(30, "network error")
            raise LLMError(f"{self.name} network error: {e}") from e
        rest = think.flush()
        if rest:
            yield LLMEvent("text", text=rest)
        if acc:
            calls = []
            for idx in sorted(acc):
                s = acc[idx]
                try:
                    args = json.loads(s["args"]) if s["args"].strip() else {}
                except json.JSONDecodeError:
                    args = {}
                calls.append(ToolCall(s["id"] or uuid.uuid4().hex[:8], s["name"], args if isinstance(args, dict) else {}))
            yield LLMEvent("tool_calls", tool_calls=calls)
        yield LLMEvent("done")
