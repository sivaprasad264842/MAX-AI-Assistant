"""Decides which model answers: local only (OFFLINE) or cloud-first with local fallback (ONLINE)."""
from __future__ import annotations

import re
from typing import Any, Sequence

from core.state import ONLINE

_COMPLEX = re.compile(
    r"\b(explain|why|how (do|does|can|would|should)|write|code|program|script|function|debug|error|bug|"
    r"analy[sz]e|compare|difference|essay|story|poem|summari[sz]e|plan|design|translate|research|"
    r"pros and cons|step by step|in detail|derive|prove|calculate|algorithm|history of)\b", re.I)
_COMMAND = re.compile(
    r"^\s*(please\s+)?(open|close|launch|start|stop|play|pause|resume|next|previous|skip|mute|unmute|set|turn|"
    r"switch|lock|shut ?down|restart|sleep|take|type|press|remember|forget|go (on|off)line|make (an? )?image|"
    r"generate|draw|show|find|search|volume|brightness)\b", re.I)


def is_complex(text: str) -> bool:
    if _COMMAND.search(text):
        return False
    words = len(text.split())
    return words >= 25 or (words >= 4 and bool(_COMPLEX.search(text)))


class Router:
    def __init__(self, local: Sequence[Any], cloud: Sequence[Any], policy: str = "smart") -> None:
        self.local = list(local)     # primary local first, then lighter fallback
        self.cloud = list(cloud)
        self.policy = policy

    def cloud_available(self) -> list[Any]:
        return [p for p in self.cloud if p.available()]

    def plan(self, text: str, mode: str) -> list[Any]:
        """Ordered provider chain for this request."""
        if mode == ONLINE:
            cloud = self.cloud_available()
            if cloud and (self.policy == "always" or is_complex(text)):
                return cloud + self.local
        return list(self.local)
