"""Long-term memory: facts, recall of past exchanges, and conversation summaries."""
from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Protocol

import numpy as np

from memory.store import Store

log = logging.getLogger("max.memory")
PAST_RX = re.compile(
    r"\b(remember|recall|last time|other chat|another chat|previous(ly)?|we (talked|discussed|spoke|chatted)|"
    r"did i (ever )?(tell|say|mention|ask)|have i (ever )?(told|said|mentioned|asked)|you (said|told me|suggested)|"
    r"yesterday|last (week|month|night)|days? ago|weeks? ago|the other day)\b", re.I)


class Embedder(Protocol):
    async def __call__(self, texts: list[str]) -> np.ndarray: ...


@dataclass
class Recall:
    kind: str
    text: str
    score: float


Summarize = Callable[[str], Awaitable[str]]


class MemoryManager:
    DUP_SCORE = 0.93
    SAME_QUESTION = 0.85

    def __init__(self, store: Store, embed: Embedder | None, recall_k: int = 4, min_score: float = 0.55,
                 recent: int = 12, summarize_after: int = 24) -> None:
        self.store = store
        self._embed = embed
        self.recall_k = recall_k
        self.min_score = min_score
        self.recent = recent
        self.summarize_after = summarize_after
        self._summarizing: set[str] = set()

    async def embed(self, texts: list[str], query: bool = False) -> np.ndarray | None:
        if self._embed is None or not texts:
            return None
        prefix = "search_query: " if query else "search_document: "
        try:
            return await self._embed([prefix + t for t in texts])
        except Exception as e:  # noqa: BLE001 - memory must never break a turn
            log.warning("embedding unavailable: %s", e)
            return None

    # ---- facts -----------------------------------------------------------
    async def remember(self, text: str) -> str:
        text = text.strip().rstrip(".")
        if not text:
            return "Nothing to remember."
        vec = await self.embed([text])
        v = vec[0] if vec is not None else None
        if v is not None:
            ids, kinds, _convs, mat = self.store.vectors()
            if len(ids):
                scores = mat @ v
                for i in np.argsort(-scores)[:3]:
                    if kinds[i] == "fact" and scores[i] >= self.DUP_SCORE:
                        self.store.update_memory(ids[i], text, v)
                        return f"Updated memory: {text}"
        self.store.add_memory("fact", text, v)
        return f"Remembered: {text}"

    async def forget(self, query: str) -> list[str]:
        q = query.strip().lower()
        facts = self.store.list_memories("fact")
        if not facts or not q:
            return []
        if q in ("everything", "all", "all facts", "everything about me"):
            for f in facts:
                self.store.delete_memory(f.id)
            return [f.text for f in facts]
        hits = [f for f in facts if q in f.text.lower()]
        if not hits:
            vec = await self.embed([query], query=True)
            if vec is not None:
                ids, kinds, _convs, mat = self.store.vectors()
                if len(ids):
                    scores = mat @ vec[0]
                    fact_ids = {f.id: f for f in facts}
                    best = [(scores[i], ids[i]) for i in range(len(ids)) if kinds[i] == "fact" and ids[i] in fact_ids]
                    best.sort(reverse=True)
                    if best and best[0][0] >= 0.6:
                        hits = [fact_ids[best[0][1]]]
        for f in hits:
            self.store.delete_memory(f.id)
        return [f.text for f in hits]

    def facts(self) -> list[str]:
        return [f.text for f in self.store.list_memories("fact")]

    # ---- recall ----------------------------------------------------------
    async def recall(self, query: str, k: int | None = None, exclude_conv: str | None = None) -> list[Recall]:
        """Most similar facts and past exchanges. Exchanges from `exclude_conv` are skipped
        (that conversation is already in the prompt as history)."""
        k = k or self.recall_k
        ids, kinds, convs, mat = self.store.vectors()
        if not len(ids):
            return []
        vec = await self.embed([query], query=True)
        if vec is None:
            return []
        scores = mat @ vec[0]
        def keep(i: int) -> bool:
            if scores[i] < self.min_score:
                return False
            if kinds[i] == "exchange":
                if exclude_conv and convs[i] == exclude_conv:
                    return False
                if scores[i] > self.SAME_QUESTION:  # same question asked before: small models parrot the old answer
                    return False
            return True

        order = [i for i in np.argsort(-scores)[: k * 3] if keep(i)]
        order = order[:k]
        texts = self.store.memory_texts([ids[i] for i in order])
        return [Recall(kinds[i], texts[ids[i]], float(scores[i])) for i in order if ids[i] in texts]

    async def context_block(self, query: str, conv_id: str | None = None) -> str:
        """Memory text placed in front of the user's message (keeps the system prompt cacheable)."""
        facts = self.facts()
        lines: list[str] = []
        if facts and len(facts) <= 15:
            lines.append("Known facts about the user: " + "; ".join(facts))
        recalls = await self.recall(query, exclude_conv=conv_id)
        fact_set = set(facts) if len(facts) <= 15 else set()
        rel_facts = [r.text for r in recalls if r.kind == "fact" and r.text not in fact_set]
        if rel_facts:
            lines.append("Relevant facts: " + "; ".join(rel_facts))
        # Snippets of other chats only when the user refers to the past; otherwise small models
        # tend to copy old answers instead of reading the current conversation.
        past = [r.text for r in recalls if r.kind == "exchange"] if PAST_RX.search(query) else []
        if past:
            lines.append("Snippets from OTHER, older chats (not this conversation; may be outdated):\n"
                         + "\n".join(f"- {p}" for p in past))
        return "\n".join(lines)

    async def record_exchange(self, conv_id: str, user: str, assistant: str) -> None:
        if len(user) < 8 or not assistant:
            return
        text = f"User: {user[:300]} | MAX: {assistant[:400]}"
        vec = await self.embed([text])
        if vec is not None:
            self.store.add_memory("exchange", text, vec[0], conv_id)

    # ---- conversation context -------------------------------------------
    SUMMARIZE_CHARS = 7000    # summarize once the unsummarized history is this big
    HARD_CAP_CHARS = 12000    # never send more than this (keeps within the model's context)

    def history(self, conv_id: str) -> tuple[str, list[dict[str, Any]]]:
        """(summary, messages since the last summary) for the prompt.

        The window is anchored at the last summary instead of sliding every turn: an unchanged
        prefix lets the LLM reuse its prompt cache, which matters a lot on small GPUs."""
        conv = self.store.get_conversation(conv_id)
        if not conv:
            return "", []
        msgs = self.store.get_messages(conv_id, after_id=conv["summarized_upto"])
        out = self._expand(msgs)
        while out and sum(len(str(m.get("content") or "")) for m in out) > self.HARD_CAP_CHARS:
            out.pop(0)
            while out and out[0]["role"] != "user":  # never start with an orphan tool result / reply
                out.pop(0)
        return conv["summary"], out

    def _expand(self, msgs: list[Any]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for m in msgs:
            if m.role not in ("user", "assistant") or not m.content:
                continue
            if m.meta.get("error"):  # failed turn: drop the error reply and the question it failed on
                if out and out[-1]["role"] == "user":
                    out.pop()
                continue
            tools = m.meta.get("tools") if m.role == "assistant" else None
            if tools:
                # Replay real tool calls so the model sees actions were done WITH tools, not just words.
                calls = [{"id": f"h{m.id}_{i}", "name": t["name"], "arguments": t.get("arguments") or {}}
                         for i, t in enumerate(tools)]
                out.append({"role": "assistant", "content": "", "tool_calls": calls})
                for c, t in zip(calls, tools):
                    out.append({"role": "tool", "tool_call_id": c["id"], "name": c["name"],
                                "content": str(t.get("result", ""))})
            out.append({"role": m.role, "content": m.content})
        return out

    def needs_summary(self, conv_id: str) -> bool:
        conv = self.store.get_conversation(conv_id)
        if not conv or conv_id in self._summarizing:
            return False
        msgs = self.store.get_messages(conv_id, after_id=conv["summarized_upto"])
        if len(msgs) <= self.recent:
            return False
        size = sum(len(m.content) + len(str(m.meta.get("tools", ""))) for m in msgs)
        return len(msgs) > self.summarize_after or size > self.SUMMARIZE_CHARS

    async def summarize(self, conv_id: str, summarize: Summarize) -> None:
        if not self.needs_summary(conv_id):
            return
        self._summarizing.add(conv_id)
        try:
            conv = self.store.get_conversation(conv_id)
            if not conv:
                return
            msgs = [m for m in self.store.get_messages(conv_id, after_id=conv["summarized_upto"])
                    if m.role in ("user", "assistant")]
            cut = max(0, len(msgs) - self.recent)
            while cut < len(msgs) and msgs[cut].role != "user":  # kept part starts with a user turn
                cut += 1
            old = msgs[:cut]
            if not old:
                return
            transcript = "\n".join(f"{m.role}: {m.content[:600]}" for m in old)
            prompt = (
                "Update the running summary of this conversation. Keep names, decisions, preferences, open tasks. "
                "Max 150 words.\n\nPrevious summary:\n" + (conv["summary"] or "(none)") +
                "\n\nNew messages:\n" + transcript
            )
            t0 = time.time()
            summary = (await summarize(prompt)).strip()
            if summary:
                self.store.set_summary(conv_id, summary, old[-1].id)
                log.info("summarized %d messages of %s in %.1fs", len(old), conv_id, time.time() - t0)
        except Exception as e:  # noqa: BLE001
            log.warning("summary failed: %s", e)
        finally:
            self._summarizing.discard(conv_id)


async def gather_quiet(*aws: Awaitable[Any]) -> None:
    await asyncio.gather(*aws, return_exceptions=True)
