"""Deterministic parser for common laptop commands.

"open VS Code and set volume to 30" runs instantly and reliably without the LLM.
If ANY clause isn't recognised (or names an app/window that doesn't exist) the whole
request goes to the LLM instead, so this can only make things faster, never wrong-er.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

Check = Callable[[str], bool]


@dataclass
class Intent:
    tool: str
    args: dict[str, Any] = field(default_factory=dict)


_LEAD = re.compile(r"^(?:(?:hey|hi|ok|okay)\s+)?(?:max\b[\s,]*)?(?:please\s+|can you\s+|could you\s+|would you\s+|will you\s+)*",
                   re.I)
_SPLIT = re.compile(r"\s*(?:,\s*(?:and\s+)?(?:then\s+)?|\s+and\s+then\s+|\s+and\s+|\s+then\s+|;\s*)\s*", re.I)
_PCT = r"(?:\s*%|\s+percent)?"
_NUM = r"(\d{1,3})"
_BAD_APP_WORDS = re.compile(
    r"\b(file|folder|document|website|site|url|link|tab|image|photo|picture|chat|conversation|email|mail|"
    r"timer|alarm|reminder|note|game of|door|window of)\b|https?:|www\.|[\\/]|\.\w{2,4}$", re.I)

RULES: list[tuple[re.Pattern[str], Callable[[re.Match[str]], Intent]]] = []


def rule(pattern: str):
    def deco(fn: Callable[[re.Match[str]], Intent]):
        RULES.append((re.compile(pattern, re.I), fn))
        return fn
    return deco


def _int(s: str | None, default: int) -> int:
    return int(s) if s else default


# volume
rule(rf"^(?:set|change|put|turn)?\s*(?:the\s+)?(?:volume|sound)(?:\s+level)?\s+(?:to|at)\s+{_NUM}{_PCT}$")(
    lambda m: Intent("set_volume", {"level": int(m.group(1))}))
rule(rf"^(?:volume|sound)\s+{_NUM}{_PCT}$")(lambda m: Intent("set_volume", {"level": int(m.group(1))}))
rule(rf"^(?:turn|bring)\s+(?:the\s+)?(?:volume|sound)\s+(up|down)(?:\s+by\s+{_NUM}{_PCT})?$")(
    lambda m: Intent("set_volume", {"change": _int(m.group(2), 10) * (1 if m.group(1).lower() == "up" else -1)}))
rule(rf"^(?:turn|bring)\s+(up|down)\s+(?:the\s+)?(?:volume|sound)(?:\s+by\s+{_NUM}{_PCT})?$")(
    lambda m: Intent("set_volume", {"change": _int(m.group(2), 10) * (1 if m.group(1).lower() == "up" else -1)}))
rule(rf"^(?:volume|sound)\s+(up|down)(?:\s+by\s+{_NUM}{_PCT})?$")(
    lambda m: Intent("set_volume", {"change": _int(m.group(2), 10) * (1 if m.group(1).lower() == "up" else -1)}))
rule(r"^(?:make it\s+)?(louder|quieter|softer)$")(
    lambda m: Intent("set_volume", {"change": 10 if m.group(1).lower() == "louder" else -10}))
rule(r"^(?:mute|silence)(?:\s+(?:the\s+)?(?:sound|audio|volume|laptop|computer|speakers?))?$")(
    lambda m: Intent("set_volume", {"mute": True}))
rule(r"^unmute(?:\s+(?:the\s+)?(?:sound|audio|volume|laptop|computer|speakers?))?$")(
    lambda m: Intent("set_volume", {"mute": False}))
# brightness
rule(rf"^(?:set|change|put|turn)?\s*(?:the\s+)?(?:screen\s+)?brightness\s+(?:to|at)\s+{_NUM}{_PCT}$")(
    lambda m: Intent("set_brightness", {"level": int(m.group(1))}))
rule(rf"^(?:turn|bring)\s+(?:the\s+)?(?:screen\s+)?brightness\s+(up|down)(?:\s+by\s+{_NUM}{_PCT})?$")(
    lambda m: Intent("set_brightness", {"change": _int(m.group(2), 20) * (1 if m.group(1).lower() == "up" else -1)}))
rule(rf"^(?:screen\s+)?brightness\s+(up|down)(?:\s+by\s+{_NUM}{_PCT})?$")(
    lambda m: Intent("set_brightness", {"change": _int(m.group(2), 20) * (1 if m.group(1).lower() == "up" else -1)}))
rule(r"^(dim|brighten)\s+(?:the\s+)?(?:screen|display)$")(
    lambda m: Intent("set_brightness", {"change": -20 if m.group(1).lower() == "dim" else 20}))
# media
rule(r"^(?:play|pause|resume|unpause)(?:\s+(?:the\s+)?(?:music|song|media|playback|video|track))?$")(
    lambda m: Intent("media_control", {"action": "play_pause"}))
rule(r"^(?:next|skip)(?:\s+(?:this\s+)?(?:track|song))?$|^(?:play\s+)?(?:the\s+)?next\s+(?:track|song)$")(
    lambda m: Intent("media_control", {"action": "next"}))
rule(r"^(?:previous|last)(?:\s+(?:track|song))?$|^(?:play\s+)?(?:the\s+)?previous\s+(?:track|song)$")(
    lambda m: Intent("media_control", {"action": "previous"}))
rule(r"^stop\s+(?:the\s+)?(?:music|playback|song|video)$")(lambda m: Intent("media_control", {"action": "stop"}))
# screen / power
rule(r"^(?:take|grab|capture)\s+(?:a\s+|me\s+a\s+)?screen\s?shot(?:\s+of\s+(?:the|my)\s+screen)?$|^screen\s?shot$")(
    lambda m: Intent("take_screenshot"))
rule(r"^lock(?:\s+(?:the|my))?(?:\s+(?:laptop|computer|pc|screen|workstation))?$")(lambda m: Intent("power", {"action": "lock"}))
rule(r"^(?:shut\s?down|power\s+off|turn\s+off)(?:\s+(?:the|my))?(?:\s+(?:laptop|computer|pc|system))?$")(
    lambda m: Intent("power", {"action": "shutdown"}))
rule(r"^(?:restart|reboot)(?:\s+(?:the|my))?(?:\s+(?:laptop|computer|pc|system))?$")(lambda m: Intent("power", {"action": "restart"}))
rule(r"^(?:put\s+(?:the\s+|my\s+)?(?:laptop|computer|pc)\s+to\s+sleep|sleep\s+(?:the\s+)?(?:laptop|computer|pc))$")(
    lambda m: Intent("power", {"action": "sleep"}))
rule(r"^cancel\s+(?:the\s+)?(?:shut\s?down|restart|reboot)$")(lambda m: Intent("power", {"action": "cancel_shutdown"}))
# mode (inside a compound command)
rule(r"^(?:go|switch\s+to|turn|change\s+to)\s+(online|offline)(?:\s+mode)?$")(
    lambda m: Intent("set_mode", {"mode": m.group(1).lower()}))

# files and notes
_KINDS = {"pdf": "pdf", "pdfs": "pdf", "photo": "", "photos": "", "picture": "", "pictures": "", "image": "", "images": "",
          "document": "", "documents": "", "doc": "", "docs": "", "file": "", "files": "", "folder": "", "spreadsheet": "",
          "presentation": "", "slides": "", "excel": "xls", "word": "doc", "powerpoint": "ppt"}


def _find(m: re.Match[str]) -> Intent:
    name = m.group(1).strip()
    kind = (m.group(2) or "").lower()
    ext = _KINDS.get(kind, "")
    return Intent("find_file", {"name": f"{name} {ext}".strip()})


rule(r"^(?:find|search\s+for|look\s+for|locate|where(?:'s|\s+is))\s+(?:my\s+|the\s+|a\s+)?(.+?)\s+"
     r"(pdfs?|photos?|pictures?|images?|documents?|docs?|files?|folder|spreadsheet|presentation|slides|excel|word|powerpoint)"
     r"(?:\s+file)?$")(_find)


def _note(m: re.Match[str]) -> Intent:
    title, text = (m.group(1) or "").strip(), m.group(2).strip()
    if not title:
        title = " ".join(text.split()[:5])
    return Intent("create_note", {"title": title, "text": text})


# Rules that must see the whole request (their free text may contain "and").
WHOLE_RULES: list[tuple[re.Pattern[str], Callable[[re.Match[str]], Intent]]] = [
    (re.compile(r"^(?:make|take|create|write|add|save)\s+(?:a\s+)?note(?:\s+(?:titled|called|named)\s+(.+?))?"
                r"\s*[:,—-]\s*(.+)$", re.I | re.S), _note),
    (re.compile(r"^note\s*[:—-]\s*()(.+)$", re.I | re.S), _note),
]

_SCREEN = re.compile(r"\b(?:my|the|this)\s+(?:screen|display|monitor)\b", re.I)
_SCREEN_VERB = re.compile(r"\b(read|look|see|what|what's|whats|explain|describe|check|tell|help|fix|error|says?)\b", re.I)
_NOT_SCREEN = re.compile(r"\b(screenshot|brightness|dim|brighten|lock|record)\b", re.I)


def _screen_question(t: str) -> Intent | None:
    if _SCREEN.search(t) and _SCREEN_VERB.search(t) and not _NOT_SCREEN.search(t):
        return Intent("read_screen", {"question": t})
    return None

_OPEN = re.compile(r"^(?:open|launch|start|run|fire\s+up|bring\s+up)(?:\s+up)?\s+(?:the\s+|my\s+)?(.+?)"
                   r"(?:\s+(?:app|application|program))?$", re.I)
_CLOSE = re.compile(r"^(?:close|quit|exit)\s+(?:the\s+|my\s+)?(.+?)(?:\s+(?:app|application|program|window))?$", re.I)
_CLOSE_ALL = re.compile(r"^close\s+all\s+(?:the\s+|my\s+)?(?:open\s+)?(.+?)\s+windows$", re.I)
_SWITCH = re.compile(r"^(?:switch|go|change|jump)\s+(?:back\s+)?to\s+(?:the\s+|my\s+)?(.+?)(?:\s+(?:app|window))?$", re.I)


def _clean(text: str) -> str:
    t = text.strip().strip(" .!?")
    t = _LEAD.sub("", t, count=1).strip()
    t = re.sub(r"[,\s]+please$", "", t, flags=re.I)
    return t.strip(" ,.!?")


def parse_clause(c: str, app_exists: Check, window_exists: Check) -> Intent | None:
    c = c.strip(" ,.!?")
    if not c:
        return None
    for rx, make in RULES:
        m = rx.match(c)
        if m:
            return make(m)
    m = _CLOSE_ALL.match(c)
    if m:
        name = m.group(1).strip()
        return Intent("close_app", {"name": name, "all_windows": True}) if window_exists(name) else None
    for rx, tool, check in ((_OPEN, "open_app", app_exists), (_CLOSE, "close_app", window_exists),
                            (_SWITCH, "switch_window", window_exists)):
        m = rx.match(c)
        if m:
            name = m.group(1).strip()
            if not name or len(name.split()) > 4 or _BAD_APP_WORDS.search(name):
                return None
            return Intent(tool, {"name": name}) if check(name) else None
    return None


def parse(text: str, app_exists: Check, window_exists: Check) -> list[Intent] | None:
    t = _clean(text)
    if not t:
        return None
    for rx, make in WHOLE_RULES:
        m = rx.match(t)
        if m:
            return [make(m)]
    screen = _screen_question(t)
    if screen is not None:
        return [screen]
    if "?" in text or len(t) > 160:
        return None
    clauses = [c for c in _SPLIT.split(t) if c and c.strip()]
    if not clauses or len(clauses) > 4:
        return None
    out = []
    for c in clauses:
        it = parse_clause(c, app_exists, window_exists)
        if it is None:
            return None
        out.append(it)
    return out
