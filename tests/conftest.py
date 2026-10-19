import hashlib
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config import Config, Profile  # noqa: E402
from llm.base import LLMEvent, ToolCall  # noqa: E402


@pytest.fixture
def cfg(tmp_path: Path) -> Config:
    c = Config.model_validate({
        "paths": {"data": str(tmp_path / "max"), "comfyui": str(tmp_path / "comfy"), "scripts": str(tmp_path / "scripts")},
        "profile": "test",
        "profiles": [Profile(name="test", llm="fake", llm_ctx=2048).model_dump()],
        "llm": {"fallback_model": ""},
        "online": {"providers": []},
        "voice": {"local_mic": False},
    })
    c.ensure_dirs()
    return c


async def fake_embed(texts: list[str]) -> np.ndarray:
    """Deterministic bag-of-words embedding so similar texts score high."""
    out = []
    for t in texts:
        t = t.split(": ", 1)[-1].lower()
        v = np.zeros(256, dtype=np.float32)
        for w in t.replace(".", " ").replace(",", " ").split():
            v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 256] += 1
        n = np.linalg.norm(v) or 1
        out.append(v / n)
    return np.vstack(out)


class ScriptedLLM:
    """Fake provider: each call pops the next scripted response (text and/or tool calls)."""

    is_local = True

    def __init__(self, script, name="fake", fail=None):
        self.script = list(script)
        self.name = name
        self.fail = fail
        self.calls = []

    def available(self):
        return True

    async def stream(self, messages, tools=None, temperature=0.6):
        self.calls.append({"messages": messages, "tools": tools})
        if self.fail:
            raise self.fail
        item = self.script.pop(0) if self.script else "ok"
        if isinstance(item, str):
            item = {"text": item}
        for word in item.get("text", "").split(" "):
            if word:
                yield LLMEvent("text", text=word + " ")
        if item.get("tools"):
            yield LLMEvent("tool_calls", tool_calls=[ToolCall(f"c{i}", n, a) for i, (n, a) in enumerate(item["tools"])])
        yield LLMEvent("done")
