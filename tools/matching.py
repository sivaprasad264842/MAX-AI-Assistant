"""Fuzzy name matching shared by app / window / file tools."""
from __future__ import annotations

import difflib
import re
from typing import Callable, Iterable, TypeVar

T = TypeVar("T")

_NOISE = ("uninstall", "readme", "help", "documentation", "release notes", "license", "website", "manual")


def norm(s: str) -> str:
    s = s.lower().replace(".exe", "")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def score(query: str, candidate: str) -> float:
    q, c = norm(query), norm(candidate)
    if not q or not c:
        return 0.0
    qs, cs = q.replace(" ", ""), c.replace(" ", "")
    if q == c or qs == cs:
        s = 1.0
    elif c.startswith(q) or cs.startswith(qs):
        s = 0.9 - min(0.2, (len(c) - len(q)) / 200)
    elif re.search(rf"\b{re.escape(q)}\b", c):
        s = 0.8 - min(0.2, (len(c) - len(q)) / 200)
    elif qs in cs:
        s = 0.7
    else:
        s = difflib.SequenceMatcher(None, q, c).ratio() * 0.75
    if any(n in c for n in _NOISE) and not any(n in q for n in _NOISE):
        s -= 0.4
    return s


def best(query: str, items: Iterable[T], key: Callable[[T], str], threshold: float = 0.5) -> T | None:
    scored = [(score(query, key(it)), i, it) for i, it in enumerate(items)]
    scored = [s for s in scored if s[0] >= threshold]
    if not scored:
        return None
    scored.sort(key=lambda s: (-s[0], s[1]))
    return scored[0][2]
