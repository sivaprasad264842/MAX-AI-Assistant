from memory.manager import MemoryManager
from memory.store import Store
from tests.conftest import fake_embed


def make(tmp_path, **kw):
    st = Store(tmp_path / "m.db")
    return st, MemoryManager(st, fake_embed, min_score=0.3, **kw)


async def test_remember_dedupes_and_forget(tmp_path):
    st, mm = make(tmp_path)
    await mm.remember("User's sister is called Anu")
    await mm.remember("User's sister is called Anu.")  # near-duplicate updates instead of adding
    await mm.remember("User likes filter coffee")
    assert len(mm.facts()) == 2
    removed = await mm.forget("coffee")
    assert removed == ["User likes filter coffee"]
    assert mm.facts() == ["User's sister is called Anu"]
    assert await mm.forget("everything") == ["User's sister is called Anu"]
    assert mm.facts() == []


async def test_context_block_includes_facts(tmp_path):
    st, mm = make(tmp_path)
    await mm.remember("User's favourite colour is teal")
    block = await mm.context_block("what colour should my logo be?")
    assert "teal" in block


async def test_past_exchanges_only_when_referring_back(tmp_path):
    st, mm = make(tmp_path)
    other = st.create_conversation()
    await mm.record_exchange(other, "What is a good beach in Goa?", "Try Palolem beach in south Goa.")
    assert "Palolem" not in await mm.context_block("good beach in Goa for kids", conv_id="x")
    assert "Palolem" in await mm.context_block("which beach in Goa did you suggest last time?", conv_id="x")
    # never from the same conversation (already in history)
    assert "Palolem" not in await mm.context_block("which beach did you suggest last time?", conv_id=other)


def test_history_replays_tools_and_skips_errors(tmp_path):
    st, mm = make(tmp_path)
    c = st.create_conversation()
    st.add_message(c, "user", "hello")
    st.add_message(c, "assistant", "I can't reach any model", {"error": True})
    st.add_message(c, "user", "open notepad")
    st.add_message(c, "assistant", "Opened notepad.", {"tools": [{"name": "open_app", "arguments": {"name": "notepad"},
                                                                  "result": "Opened notepad."}]})
    _, h = mm.history(c)
    roles = [m["role"] for m in h]
    assert roles == ["user", "assistant", "tool", "assistant"]
    assert h[0]["content"] == "open notepad"
    assert h[1]["tool_calls"][0]["name"] == "open_app" and h[2]["tool_call_id"] == h[1]["tool_calls"][0]["id"]


async def test_summary_kicks_in(tmp_path):
    st, mm = make(tmp_path, recent=4, summarize_after=6)
    c = st.create_conversation()
    for i in range(8):
        st.add_message(c, "user" if i % 2 == 0 else "assistant", f"message {i}")
    assert mm.needs_summary(c)

    async def summarize(prompt):
        assert "message 0" in prompt
        return "They counted messages."

    await mm.summarize(c, summarize)
    summary, h = mm.history(c)
    assert summary == "They counted messages." and [m["content"] for m in h] == [f"message {i}" for i in range(4, 8)]
    assert not mm.needs_summary(c)


def test_store_backup(tmp_path):
    st, _ = make(tmp_path)
    c = st.create_conversation(title="x")
    st.add_message(c, "user", "hi")
    st.backup_to(tmp_path / "b" / "copy.db")
    copy = Store(tmp_path / "b" / "copy.db")
    assert copy.get_messages(c)[0].content == "hi"
