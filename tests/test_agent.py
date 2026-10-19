import asyncio

import pytest

from core.agent import Turn
from core.app import Max
from llm.base import LLMError
from llm.router import Router
from tests.conftest import ScriptedLLM, fake_embed


@pytest.fixture
async def app(cfg):
    a = Max(cfg, with_voice=False)
    a._embed = fake_embed  # type: ignore[method-assign]
    a.memory._embed = fake_embed

    async def no_intents(text):
        return None

    a.parse_intents = no_intents  # keep tests independent of the real desktop
    yield a
    await a.ollama.close()
    a.store.close()


def use(app, *providers):
    app.router = Router(list(providers), [], "smart")


async def run(app, text, confirm=None, platform="linux"):
    events = []

    async def emit(ev):
        events.append(ev)

    async def no(tool, args, summary):
        return False

    cid = app.store.create_conversation()
    out = await app.agent.run(Turn(text=text, conv_id=cid, device="test", platform=platform), emit, confirm or no)
    return out, events, cid


async def test_plain_answer_is_streamed_and_saved(app):
    use(app, ScriptedLLM(["Hello there, friend."]))
    out, events, cid = await run(app, "hi")
    assert out == "Hello there, friend."
    assert "".join(e["text"] for e in events if e["type"] == "delta").strip() == out
    assert [m.role for m in app.store.get_messages(cid)] == ["user", "assistant"]
    assert app.store.get_conversation(cid)["title"] == "hi"


async def test_tool_loop(app):
    llm = ScriptedLLM([{"text": "Saving.", "tools": [("remember", {"fact": "User likes chess"})]}, "Saved it."])
    use(app, llm)
    out, events, cid = await run(app, "remember I like chess")
    assert app.memory.facts() == ["User likes chess"]
    assert [e["status"] for e in events if e["type"] == "tool"] == ["running", "done"]
    second = llm.calls[1]["messages"]
    assert second[-1]["role"] == "tool" and "Remembered" in second[-1]["content"]
    assert out == "Saving.\n\nSaved it."
    assert app.store.get_messages(cid)[-1].meta["tools"][0]["name"] == "remember"


async def test_fallback_to_next_provider(app):
    broken = ScriptedLLM([], name="broken", fail=LLMError("down"))
    use(app, broken, ScriptedLLM(["Backup answer."], name="backup"))
    out, events, _ = await run(app, "hi")
    assert out == "Backup answer."
    assert any(e["type"] == "notice" for e in events)


async def test_all_providers_down(app):
    use(app, ScriptedLLM([], fail=LLMError("down")))
    out, _, cid = await run(app, "hi")
    assert "can't reach any language model" in out
    assert app.store.get_messages(cid)[-1].meta.get("error") is True


async def test_mode_fast_path(app):
    use(app, ScriptedLLM(["should not be called"]))
    out, _, _ = await run(app, "Max, go online")
    assert app.state.mode == "online" and "Online mode" in out
    out, _, _ = await run(app, "go offline")
    assert app.state.mode == "offline"


async def test_online_notice_and_cloud_fallback(app):
    cloud = ScriptedLLM([], name="gemini", fail=LLMError("rate limited"))
    cloud.is_local = False
    app.router = Router([ScriptedLLM(["Local answer."])], [cloud], "always")
    app.state.mode = "online"
    out, events, _ = await run(app, "Explain quantum tunnelling in detail please")
    notices = [e["text"] for e in events if e["type"] == "notice"]
    assert notices[0].startswith("Going online") and any("answering locally" in n for n in notices)
    assert out == "Local answer."


async def test_cancel_saves_partial(app):
    class Slow(ScriptedLLM):
        async def stream(self, messages, tools=None, temperature=0.6):
            from llm.base import LLMEvent

            yield LLMEvent("text", text="Partial ")
            await asyncio.sleep(10)
            yield LLMEvent("done")

    use(app, Slow([]))
    cid = app.store.create_conversation()

    async def emit(ev):
        pass

    async def no(*a):
        return False

    task = asyncio.create_task(app.agent.run(Turn(text="tell me a long story", conv_id=cid, device="t", platform="linux"),
                                             emit, no))
    await asyncio.sleep(0.2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert app.store.get_messages(cid)[-1].meta.get("interrupted") is True
