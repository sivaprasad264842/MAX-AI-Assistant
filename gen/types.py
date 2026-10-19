"""Shared types for image generation: request, result, progress and provider errors."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

# A provider reports progress as (fraction 0..1, short stage text).
ProgressFn = Callable[[float, str], Awaitable[None]]


async def no_progress(_: float, __: str) -> None:
    return None


@dataclass
class GenRequest:
    prompt: str
    negative_prompt: str = ""
    width: int = 512
    height: int = 512
    steps: int | None = None          # None = preset default
    seed: int = 0                     # 0 = random (resolved by ImageService before any provider runs)
    model: str | None = None          # provider-specific override
    preset: str = "fast"              # fast | quality | photoreal
    source_image: str = ""            # img2img: path of the source image on the laptop
    denoise: float = 1.0              # img2img strength
    upscale: bool = False             # HD 2x pass on source_image


@dataclass
class GenResult:
    image: bytes
    provider: str
    model: str
    seed: int
    width: int
    height: int
    steps: int | None = None
    seconds: float = 0.0
    mime: str = "image/png"
    extra: dict[str, Any] = field(default_factory=dict)


class ProviderError(Exception):
    """A provider couldn't produce the image.

    kind decides what ImageService does next:
      unavailable | not_configured | oom | crashed | timeout | rate_limited | server | rejected -> try the next provider
      blocked -> stop (content hard-block; never retried elsewhere)
      cancelled -> stop
    """

    FALLBACK_KINDS = {"unavailable", "not_configured", "oom", "crashed", "timeout", "rate_limited", "server",
                      "rejected", "bad_response"}

    def __init__(self, provider: str, kind: str, message: str) -> None:
        super().__init__(message)
        self.provider = provider
        self.kind = kind
        self.message = message

    @property
    def should_fallback(self) -> bool:
        return self.kind in self.FALLBACK_KINDS

    def __str__(self) -> str:
        return f"{self.provider}: {self.message}"


class ContentBlocked(Exception):
    """Prompt hit one of the two hard blocks. The message is safe to show to the user."""
