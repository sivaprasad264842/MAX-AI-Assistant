"""Local LLM via Ollama's native API (streaming, tools, keep_alive control)."""
from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any, AsyncIterator

import httpx
import numpy as np

from llm.base import Cooldown, LLMError, LLMEvent, ThinkFilter, ToolCall

log = logging.getLogger("max.ollama")


def _to_ollama(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for m in messages:
        role = m["role"]
        msg: dict[str, Any] = {"role": role, "content": m.get("content") or ""}
        if role == "assistant" and m.get("tool_calls"):
            msg["tool_calls"] = [{"function": {"name": tc["name"], "arguments": tc["arguments"]}} for tc in m["tool_calls"]]
        if role == "tool":
            msg["tool_name"] = m.get("name", "")
        if m.get("images"):
            msg["images"] = m["images"]
        out.append(msg)
    return out


class OllamaClient:
    """Thin async wrapper for Ollama management calls (shared by all local providers)."""

    def __init__(self, base_url: str, timeout: float = 180) -> None:
        self.base = base_url.rstrip("/")
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=5))

    async def close(self) -> None:
        await self.http.aclose()

    async def alive(self) -> bool:
        try:
            r = await self.http.get(f"{self.base}/api/version", timeout=3)
            return r.status_code == 200
        except httpx.HTTPError:
            return False

    async def models(self) -> set[str]:
        r = await self.http.get(f"{self.base}/api/tags", timeout=10)
        r.raise_for_status()
        names = set()
        for m in r.json().get("models", []):
            names.add(m["name"])
            names.add(m["name"].removesuffix(":latest"))
        return names

    async def loaded(self) -> list[str]:
        try:
            r = await self.http.get(f"{self.base}/api/ps", timeout=5)
            return [m["name"] for m in r.json().get("models", [])]
        except (httpx.HTTPError, ValueError):
            return []

    async def unload_all(self) -> list[str]:
        names = await self.loaded()
        for n in names:
            try:
                await self.http.post(f"{self.base}/api/generate", json={"model": n, "keep_alive": 0}, timeout=30)
            except httpx.HTTPError as e:
                log.warning("unload %s failed: %s", n, e)
        return names

    async def warm(self, provider: "OllamaProvider", messages: list[dict[str, Any]] | None = None,
                   tools: list[dict[str, Any]] | None = None) -> None:
        """Load a model with exactly the options chat requests use (else Ollama reloads it).
        With messages/tools, also pre-fill the prompt cache with the shared prefix (system + tools)."""
        t0 = time.time()
        try:
            if messages:
                body: dict[str, Any] = {"model": provider.model, "messages": _to_ollama(messages), "stream": False,
                                        "keep_alive": provider.keep_alive,
                                        "options": {**provider.options(provider.last_temperature), "num_predict": 1}}
                if tools:
                    body["tools"] = tools
                if provider._send_think:
                    body["think"] = False
                r = await self.http.post(f"{self.base}/api/chat", json=body, timeout=600)
            else:
                r = await self.http.post(f"{self.base}/api/generate", json={
                    "model": provider.model, "keep_alive": provider.keep_alive, "options": provider.options()},
                    timeout=300)
            if r.status_code >= 500 and provider.forcing_gpu:
                log.warning("full GPU load of %s failed; using Ollama's automatic split for now", provider.model)
                provider.gpu_fallback()
                await self.warm(provider, messages, tools)
                return
            log.info("warmed %s in %.1fs%s", provider.model, time.time() - t0, " (prompt cache primed)" if messages else "")
        except httpx.HTTPError as e:
            log.warning("warm-up of %s failed: %r", provider.model, e)

    async def embed(self, model: str, texts: list[str]) -> np.ndarray:
        r = await self.http.post(
            f"{self.base}/api/embed",
            # num_gpu 0 keeps the embedder on CPU so it never competes with the brain for VRAM.
            json={"model": model, "input": texts, "keep_alive": "30m", "options": {"num_gpu": 0}},
            timeout=60,
        )
        r.raise_for_status()
        vecs = np.asarray(r.json()["embeddings"], dtype=np.float32)
        norms = np.linalg.norm(vecs, axis=1, keepdims=True)
        norms[norms == 0] = 1
        return vecs / norms


class OllamaProvider:
    is_local = True

    def __init__(self, client: OllamaClient, model: str, num_ctx: int, keep_alive: str,
                 name: str | None = None, num_gpu: int | None = None) -> None:
        self.client = client
        self.model = model
        self.num_ctx = num_ctx
        self.keep_alive = keep_alive
        self.num_gpu = num_gpu
        self.name = name or f"local:{model}"
        self.cooldown = Cooldown()
        self._send_think = True
        self._full_gpu_retry_at = 0.0
        self.last_temperature = 0.4

    def available(self) -> bool:
        return not self.cooldown.active()

    @property
    def forcing_gpu(self) -> bool:
        """True while we pin all layers to the GPU (num_gpu > 0) and haven't fallen back recently."""
        return bool(self.num_gpu) and time.time() >= self._full_gpu_retry_at

    def gpu_fallback(self, seconds: float = 300) -> None:
        """Full-GPU load failed (VRAM busy): use Ollama's automatic split for a while, then try again."""
        self._full_gpu_retry_at = time.time() + seconds

    def options(self, temperature: float | None = None) -> dict[str, Any]:
        opts: dict[str, Any] = {"num_ctx": self.num_ctx}
        if self.num_gpu == 0 or self.forcing_gpu:  # 0 = CPU only (always honoured)
            opts["num_gpu"] = self.num_gpu
        if temperature is not None:
            opts["temperature"] = temperature
        return opts

    async def stream(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None,
                     temperature: float = 0.6) -> AsyncIterator[LLMEvent]:
        for attempt in range(2):
            started = False
            try:
                async for ev in self._stream(messages, tools, temperature):
                    started = True
                    yield ev
                return
            except LLMError as e:
                if not started and attempt == 0:
                    # Older/newer Ollama builds may reject the "think" flag: retry once without it.
                    if str(e) == "retry without think":
                        continue
                    # Forcing all layers onto the GPU can fail when other apps hold VRAM.
                    if self.forcing_gpu and (e.status or 0) >= 500:
                        log.warning("full GPU load failed (%s); retrying with automatic split", e)
                        self.gpu_fallback()
                        continue
                raise

    async def _stream(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
                      temperature: float) -> AsyncIterator[LLMEvent]:
        self.last_temperature = temperature
        body: dict[str, Any] = {
            "model": self.model,
            "messages": _to_ollama(messages),
            "stream": True,
            "keep_alive": self.keep_alive,
            "options": self.options(temperature),
        }
        if tools:
            body["tools"] = tools
        if self._send_think:
            body["think"] = False
        think = ThinkFilter()
        calls: list[ToolCall] = []
        try:
            async with self.client.http.stream("POST", f"{self.client.base}/api/chat", json=body) as r:
                if r.status_code != 200:
                    text = (await r.aread()).decode("utf-8", "replace")
                    if r.status_code == 400 and "think" in text.lower() and self._send_think:
                        self._send_think = False
                        raise LLMError("retry without think", retryable=True, status=400)
                    missing = r.status_code == 404 or "not found" in text.lower()
                    raise LLMError(f"ollama {r.status_code}: {text[:200]}", status=r.status_code,
                                   model_missing=missing, retryable=not missing)
                async for line in r.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        chunk = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if "error" in chunk:
                        raise LLMError(f"ollama: {chunk['error']}")
                    msg = chunk.get("message") or {}
                    if msg.get("content"):
                        t = think.feed(msg["content"])
                        if t:
                            yield LLMEvent("text", text=t)
                    for tc in msg.get("tool_calls") or []:
                        fn = tc.get("function") or {}
                        args = fn.get("arguments") or {}
                        if isinstance(args, str):
                            try:
                                args = json.loads(args)
                            except json.JSONDecodeError:
                                args = {}
                        calls.append(ToolCall(tc.get("id") or uuid.uuid4().hex[:8], fn.get("name", ""), args))
                    if chunk.get("done"):
                        ns = 1e9
                        log.info("%s: prompt %s tok in %.2fs, output %s tok in %.2fs (load %.2fs)", self.model,
                                 chunk.get("prompt_eval_count", 0), chunk.get("prompt_eval_duration", 0) / ns,
                                 chunk.get("eval_count", 0), chunk.get("eval_duration", 0) / ns,
                                 chunk.get("load_duration", 0) / ns)
                        break
        except httpx.ConnectError as e:
            raise LLMError("Ollama is not running", retryable=False) from e
        except httpx.TimeoutException as e:
            raise LLMError("Ollama timed out (model still loading?)") from e
        except httpx.HTTPError as e:
            raise LLMError(f"ollama connection error: {e!r}") from e
        rest = think.flush()
        if rest:
            yield LLMEvent("text", text=rest)
        if calls:
            yield LLMEvent("tool_calls", tool_calls=calls)
        yield LLMEvent("done")
