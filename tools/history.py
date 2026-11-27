"""Search past conversations: "what did we talk about ...", "that task from yesterday", updates on earlier work.

Every chat is stored in SQLite (memory/store.py). This finds the chats where a topic came up by keyword AND by
meaning (the same embeddings memory recall uses), and returns them as headlines (chat title + date) with the
matching lines, so MAX can say where it was discussed and pick up from there.
"""
from __future__ import annotations

import re
import time
from typing import Any

from tools.registry import Registry, ToolContext, ToolFailure, ToolResult, params

ALL_OS = ("win32", "linux", "darwin")
STOP = set("""a an and are about at be but by can could did do does for from had has have how i in is it its last
me my of on or our please previous so that the their them then there these this those time to talked talk us was
we were what when where which who why will with would you your max chat chats conversation conversations earlier
yesterday today week month ago tell remind remember said say discuss discussed""".split())
OUT_CHARS = 3500


def _when(ts: float) -> str:
    return time.strftime("%a %d %b %Y, %H:%M", time.localtime(ts))


def terms_of(query: str) -> list[str]:
    words = re.findall(r"[\w'+#.-]{3,}", query.lower())
    return list(dict.fromkeys(w.strip(".'") for w in words if w not in STOP))[:8]


def _since(days: int) -> float:
    return time.time() - days * 86400 if days and days > 0 else 0.0


def _snip(text: str, terms: list[str], width: int = 160) -> str:
    low = text.lower()
    pos = min((low.find(t) for t in terms if t in low), default=0)
    start = max(0, pos - width // 3)
    s = re.sub(r"\s+", " ", text[start:start + width]).strip()
    return ("…" if start else "") + s + ("…" if start + width < len(text) else "")


async def search_past_chats(query: str, ctx: ToolContext, days: int = 0) -> ToolResult:
    app = ctx.services
    store = app.store
    terms = terms_of(query)
    since = _since(days)
    hits: dict[str, dict[str, Any]] = {}

    def bucket(cid: str, title: str, updated: float) -> dict[str, Any]:
        return hits.setdefault(cid, {"title": title, "updated": updated, "score": 0.0, "lines": [], "terms": set()})

    for m in store.search_messages(terms, since=since, limit=80) if terms else []:
        if m["conv_id"] == ctx.conv_id:
            continue  # the current chat is already in the prompt
        b = bucket(m["conv_id"], m["title"], m["updated"])
        matched = {t for t in terms if t in m["content"].lower()}
        b["terms"] |= matched
        if len(b["lines"]) < 3:
            who = "you" if m["role"] == "user" else "MAX"
            b["lines"].append(f"{who} ({_when(m['created'])}): {_snip(m['content'], terms)}")

    # meaning-based: past exchanges whose embedding is close to the question
    try:
        ids, kinds, convs, mat = store.vectors()
        if len(ids):
            vec = await app.memory.embed([query], query=True)
            if vec is not None:
                scores = mat @ vec[0]
                order = scores.argsort()[::-1][:12]
                texts = store.memory_texts([ids[i] for i in order])
                for i in order:
                    cid = convs[i]
                    if kinds[i] != "exchange" or not cid or cid == ctx.conv_id or scores[i] < 0.45:
                        continue
                    conv = store.get_conversation(cid)
                    if not conv or conv["updated"] < since:
                        continue
                    b = bucket(cid, conv["title"], conv["updated"])
                    b["score"] = max(b["score"], float(scores[i]))
                    if len(b["lines"]) < 3:
                        b["lines"].append(_snip(texts.get(ids[i], ""), terms or [""], 200))
    except Exception:  # noqa: BLE001 - keyword results are still useful if embeddings are down
        pass

    if not hits:
        span = f" in the last {days} days" if days else ""
        return ToolResult(True, f"No earlier chats mention '{query}'{span}.", {"chats": []})
    ranked = sorted(hits.items(), key=lambda kv: (len(kv[1]["terms"]) + kv[1]["score"] * 2, kv[1]["updated"]),
                    reverse=True)[:6]
    parts, out = [], 0
    for cid, b in ranked:
        block = f"## {b['title']} — {_when(b['updated'])} (chat {cid})\n" + "\n".join(f"- {x}" for x in b["lines"])
        if out + len(block) > OUT_CHARS:
            break
        parts.append(block)
        out += len(block)
    return ToolResult(True, "Earlier chats about this, best match first (headline = chat title):\n\n" +
                      "\n\n".join(parts), {"chats": [cid for cid, _ in ranked]})


async def recent_chats(ctx: ToolContext, days: int = 7) -> ToolResult:
    days = max(1, min(int(days or 7), 365))
    convs = ctx.services.store.conversations_since(_since(days), limit=25)
    convs = [c for c in convs if c["id"] != ctx.conv_id]
    if not convs:
        return ToolResult(True, f"No other chats in the last {days} days.", {"chats": []})
    lines = []
    for c in convs:
        summ = f"\n  summary: {c['summary'][:240]}" if c.get("summary") else ""
        lines.append(f"- {c['title']} — {_when(c['updated'])}, {c['n']} messages ({c['channel']}, chat {c['id']}){summ}")
    text = f"Chats from the last {days} days, newest first:\n" + "\n".join(lines)
    return ToolResult(True, text[:OUT_CHARS], {"chats": [c["id"] for c in convs]})


async def read_past_chat(chat_id: str, ctx: ToolContext) -> ToolResult:
    store = ctx.services.store
    conv = store.get_conversation(chat_id.strip())
    if conv is None:
        raise ToolFailure("No chat with that id. Use search_past_chats or recent_chats first.")
    msgs = [m for m in store.get_messages(conv["id"]) if m.role in ("user", "assistant")]
    body = "\n".join(f"{'you' if m.role == 'user' else 'MAX'}: {re.sub(chr(10) + '+', ' ', m.content)[:500]}"
                     for m in msgs[-30:])
    head = f"## {conv['title']} — {_when(conv['updated'])}\n"
    if conv.get("summary"):
        head += f"Earlier part, summarised: {conv['summary'][:600]}\n"
    return ToolResult(True, (head + body)[-OUT_CHARS:], {"chat": conv["id"]})


def register(reg: Registry) -> None:
    # Past chats can quote web pages or screen text, so their content counts as untrusted too.
    reg.tool("search_past_chats", "Find earlier conversations about a topic (keywords and meaning). Returns chat "
             "headlines with dates and the matching lines.",
             params({"query": {"type": "string", "description": "the topic, e.g. 'GPU upgrade' or 'resume edits'"},
                     "days": {"type": "integer", "description": "only the last N days; 0 = all time"}}, ["query"]),
             os=ALL_OS, untrusted_output=True)(search_past_chats)
    reg.tool("recent_chats", "List recent conversations (headlines, dates, summaries) for 'what did we do this week'.",
             params({"days": {"type": "integer", "description": "default 7"}}), os=ALL_OS,
             untrusted_output=True)(recent_chats)
    reg.tool("read_past_chat", "Read the last messages of one earlier chat (id from search_past_chats/recent_chats).",
             params({"chat_id": {"type": "string"}}, ["chat_id"]), os=ALL_OS, untrusted_output=True)(read_past_chat)
