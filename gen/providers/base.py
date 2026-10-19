from __future__ import annotations

from typing import Protocol

from gen.types import GenRequest, GenResult, ProgressFn


class ImageProvider(Protocol):
    name: str
    is_local: bool

    def configured(self) -> tuple[bool, str]:
        """(usable, reason if not). Cheap: no network."""
        ...

    async def generate(self, req: GenRequest, progress: ProgressFn) -> GenResult:
        ...


def snap(v: int, step: int = 16, lo: int = 256, hi: int = 2048) -> int:
    return max(lo, min(hi, int(v) // step * step))
