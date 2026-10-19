"""Shared LLM types.

Internal message format (provider-neutral):
  {"role": "system"|"user"|"assistant"|"tool", "content": str,
   "tool_calls": [{"id", "name", "arguments": dict}],   # assistant only
   "tool_call_id": str, "name": str,                     # tool only
   "images": [base64 str]}                               # user only
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Protocol


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "arguments": self.arguments}


@dataclass
class LLMEvent:
    type: str  # "text" | "tool_calls" | "done"
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)


class LLMError(Exception):
    def __init__(self, message: str, *, retryable: bool = True, status: int | None = None,
                 retry_after: float | None = None, model_missing: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.status = status
        self.retry_after = retry_after
        self.model_missing = model_missing


class ChatProvider(Protocol):
    name: str
    is_local: bool

    def available(self) -> bool: ...

    def stream(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None,
               temperature: float = 0.6) -> AsyncIterator[LLMEvent]: ...


class Cooldown:
    """Tracks when a provider may be used again after errors / rate limits."""

    def __init__(self) -> None:
        self.until = 0.0
        self.reason = ""

    def active(self) -> bool:
        return time.time() < self.until

    def trip(self, seconds: float, reason: str) -> None:
        self.until = time.time() + seconds
        self.reason = reason


class ThinkFilter:
    """Removes <think>...</think> spans from a token stream."""

    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self) -> None:
        self.inside = False
        self.pending = ""

    def feed(self, text: str) -> str:
        self.pending += text
        out = []
        while self.pending:
            if self.inside:
                i = self.pending.find(self.CLOSE)
                if i == -1:
                    self.pending = self.pending[-(len(self.CLOSE) - 1):]
                    break
                self.pending = self.pending[i + len(self.CLOSE):].lstrip()
                self.inside = False
            else:
                i = self.pending.find(self.OPEN)
                if i == -1:
                    # keep a possible partial "<thi" at the end
                    keep = 0
                    for k in range(min(len(self.OPEN) - 1, len(self.pending)), 0, -1):
                        if self.OPEN.startswith(self.pending[-k:]):
                            keep = k
                            break
                    out.append(self.pending[: len(self.pending) - keep])
                    self.pending = self.pending[len(self.pending) - keep:]
                    break
                out.append(self.pending[:i])
                self.pending = self.pending[i + len(self.OPEN):]
                self.inside = True
        return "".join(out)

    def flush(self) -> str:
        rest = "" if self.inside else self.pending
        self.pending = ""
        return rest
