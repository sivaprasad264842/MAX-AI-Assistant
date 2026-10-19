"""Text helpers: speech cleanup, streaming sentence chunking, wake-phrase matching."""
from __future__ import annotations

import re

CODE_NOTE = "I've put the code on screen."

_ABBREV = {"mr.", "mrs.", "ms.", "dr.", "st.", "vs.", "etc.", "e.g.", "i.e.", "approx.", "no.", "fig."}
_BOUNDARY = re.compile(r"(?<=[.!?])[\"')\]]*\s+|\n+")
_CLAUSE = re.compile(r"[,;:]\s+|\s*[—–]\s*|\s+-\s+")  # comma, semicolon, colon, em/en dash
_THINK = re.compile(r"<think>.*?</think>\s*", re.S)
_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿⬀-⯿️‍]")


def strip_think(text: str) -> str:
    """Remove <think>...</think> blocks some models emit."""
    text = _THINK.sub("", text)
    if "<think>" in text:  # unterminated block: drop everything after it
        text = text.split("<think>", 1)[0]
    return text


def clean_for_speech(text: str) -> str:
    """Turn a markdown-ish sentence into something pleasant to read aloud."""
    t = text
    t = re.sub(r"`([^`]*)`", r"\1", t)                      # inline code
    t = t.replace("`", "")
    t = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", t)          # images
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)           # links -> text
    t = re.sub(r"https?://\S+", "a link", t)
    t = re.sub(r"^\s{0,3}#{1,6}\s*", "", t, flags=re.M)      # headings
    t = re.sub(r"^\s*(?:[-*+•]|\d+[.)])\s+", "", t, flags=re.M)  # list markers
    t = re.sub(r"^\s*>\s?", "", t, flags=re.M)               # quotes
    t = re.sub(r"(\*\*|__|\*|_|~~)(?=\S)(.+?)(?<=\S)\1", r"\2", t)  # bold/italic/strike
    t = t.replace("|", " ").replace("*", "")
    t = _EMOJI.sub("", t)
    t = re.sub(r"^[-=:\s]{3,}$", "", t, flags=re.M)          # table rules / hr
    t = re.sub(r"\s+", " ", t).strip()
    return t


def _speakable(s: str) -> bool:
    return bool(re.search(r"[A-Za-z0-9ऀ-ൿ]", s))


def split_sentences(text: str, final: bool = False, soft_limit: int = 140) -> tuple[list[str], str]:
    """Split complete sentences off the front of text. Returns (sentences, remainder).
    A clause longer than soft_limit is cut at a comma so speech can start sooner."""
    out: list[str] = []
    start = 0
    for m in _BOUNDARY.finditer(text):
        piece = text[start:m.start()].strip() if m.group().startswith("\n") else text[start:m.end()].strip()
        last_word = piece.rsplit(" ", 1)[-1].lower() if piece else ""
        if last_word in _ABBREV:
            continue
        if piece:
            out.append(piece)
        start = m.end()
    rest = text[start:]
    # Long clause without a full stop: break at a comma so speech starts sooner.
    if not final and len(rest) > soft_limit:
        marks = [m.end() for m in _CLAUSE.finditer(rest) if m.start() >= 20]
        before = [i for i in marks if i <= soft_limit]
        cut = before[-1] if before else (marks[0] if marks and marks[0] <= soft_limit * 1.6 else -1)
        if cut < 0 and len(rest) > soft_limit * 1.4:  # no punctuation at all: break between words
            cut = rest.rfind(" ", 20, soft_limit) + 1
        if cut > 0:
            out.append(rest[:cut].strip())
            rest = rest[cut:]
    if final and rest.strip():
        out.append(rest.strip())
        rest = ""
    return out, rest


class SpeechChunker:
    """Feed streamed LLM text, get back speakable sentences. Code blocks are skipped."""

    def __init__(self) -> None:
        self.buf = ""
        self.in_code = False
        self.code_noted = False
        self.count = 0

    @property
    def soft_limit(self) -> int:
        # Short first chunk = sooner first audio; later chunks are synthesized while earlier ones play.
        return 40 if self.count == 0 else 120

    def _emit(self, pieces: list[str], out: list[str]) -> None:
        for p in pieces:
            c = clean_for_speech(p)
            if _speakable(c):
                out.append(c)
                self.count += 1

    def feed(self, text: str) -> list[str]:
        self.buf += text
        out: list[str] = []
        while True:
            if self.in_code:
                end = self.buf.find("```")
                if end == -1:
                    self.buf = self.buf[-2:]  # a fence may be split across chunks
                    return out
                self.buf = self.buf[end + 3:]
                self.in_code = False
                continue
            start = self.buf.find("```")
            if start == -1:
                sentences, rest = split_sentences(self.buf, soft_limit=self.soft_limit)
                self._emit(sentences, out)
                self.buf = rest
                return out
            sentences, _ = split_sentences(self.buf[:start], final=True)
            self._emit(sentences, out)
            if not self.code_noted:
                out.append(CODE_NOTE)
                self.code_noted = True
            self.buf = self.buf[start + 3:]
            self.in_code = True

    def flush(self) -> list[str]:
        out: list[str] = []
        if not self.in_code:
            sentences, _ = split_sentences(self.buf, final=True)
            self._emit(sentences, out)
        self.buf = ""
        self.in_code = False
        return out


# ---- wake phrase ---------------------------------------------------------
_MAX_SOUNDS = r"(?:max|maxx|macs|macks|mack|maks|mags|mex|marks)"
_GREETINGS = r"(?:hey|hi|hello|okay|ok|yo|a|hay|he)"


def _wake_regex(phrases: list[str]) -> re.Pattern[str]:
    greet = {_GREETINGS}
    for p in phrases:
        words = p.lower().split()
        if len(words) >= 2 and words[-1] == "max":
            greet.add(re.escape(" ".join(words[:-1])).replace(r"\ ", r"[\s,]+"))
    g = "|".join(sorted(greet))
    # optional filler word, optional greeting, then "max"
    return re.compile(
        rf"^\W*(?:(?:um|uh|so|oh|and)\W+)?(?:(?:{g})[\s,.!-]+)?{_MAX_SOUNDS}\b[\s,.!?:-]*",
        re.I,
    )


_wake_cache: dict[tuple[str, ...], re.Pattern[str]] = {}


def match_wake(text: str, phrases: list[str]) -> tuple[bool, str]:
    """Return (matched, command_after_wake_phrase)."""
    key = tuple(phrases)
    rx = _wake_cache.get(key)
    if rx is None:
        rx = _wake_cache[key] = _wake_regex(phrases)
    m = rx.match(text.strip())
    if not m:
        return False, ""
    return True, text.strip()[m.end():].strip()


CONFIRM_YES = re.compile(r"\b(yes|yeah|yep|sure|do it|go ahead|confirm(ed)?|proceed|okay|ok)\b", re.I)
CONFIRM_NO = re.compile(r"\b(no|nope|cancel|stop|don't|do not|abort|never ?mind)\b", re.I)


def parse_confirmation(text: str, strict: bool) -> bool | None:
    """Spoken/typed answer to a confirmation. strict=True requires the word 'confirm'."""
    t = text.lower()
    if CONFIRM_NO.search(t):
        return False
    if strict:
        return True if re.search(r"\bconfirm", t) else None
    return True if CONFIRM_YES.search(t) else None
