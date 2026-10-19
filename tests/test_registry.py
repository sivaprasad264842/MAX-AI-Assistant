import json

import pytest

from tools.registry import CONFIRM, AuditLog, Registry, ToolContext, ToolFailure, coerce_args, params


@pytest.fixture
def reg(tmp_path):
    r = Registry(AuditLog(tmp_path / "audit.jsonl"))
    r.tool("add", "add numbers", params({"a": {"type": "integer"}, "b": {"type": "integer"}}, ["a", "b"]),
           os=("win32", "linux", "darwin"))(lambda a, b: a + b)
    r.tool("wipe", "dangerous", params({"what": {"type": "string"}}, ["what"]), risk=CONFIRM,
           os=("win32", "linux", "darwin"), summary=lambda a: f"Wipe {a['what']}")(lambda what: f"wiped {what}")

    def boom():
        raise RuntimeError("kaput")

    r.tool("boom", "crashes", os=("win32", "linux", "darwin"))(boom)

    def nope():
        raise ToolFailure("not today")

    r.tool("nope", "fails", os=("win32", "linux", "darwin"))(nope)
    return r


def test_coerce_args():
    s = params({"n": {"type": "integer"}, "on": {"type": "boolean"}, "m": {"type": "string", "enum": ["a", "b"]}}, ["n"])
    assert coerce_args(s, {"n": "42", "on": "yes", "junk": 1}) == {"n": 42, "on": True}
    with pytest.raises(ToolFailure):
        coerce_args(s, {})
    with pytest.raises(ToolFailure):
        coerce_args(s, {"n": 1, "m": "z"})


async def test_safe_tool_runs_and_is_audited(reg, tmp_path):
    res = await reg.execute("add", {"a": 2, "b": "3"}, ToolContext(device="phone"), None)
    assert res.ok and res.content == "5"
    entry = json.loads((tmp_path / "audit.jsonl").read_text().splitlines()[-1])
    assert entry["tool"] == "add" and entry["device"] == "phone" and entry["outcome"] == "ok"


async def test_confirm_required(reg):
    asked = []

    async def deny(tool, args, summary):
        asked.append(summary)
        return False

    async def allow(tool, args, summary):
        return True

    res = await reg.execute("wipe", {"what": "disk"}, ToolContext(), deny)
    assert not res.ok and "NOT performed" in res.content and asked == ["Wipe disk"]
    res = await reg.execute("wipe", {"what": "disk"}, ToolContext(), None)  # no way to confirm -> refuse
    assert not res.ok
    res = await reg.execute("wipe", {"what": "disk"}, ToolContext(), allow)
    assert res.ok and res.content == "wiped disk"


async def test_failures_are_contained(reg):
    assert (await reg.execute("boom", {}, ToolContext(), None)).content.startswith("Tool error: RuntimeError")
    assert (await reg.execute("nope", {}, ToolContext(), None)).content == "not today"
    assert not (await reg.execute("does_not_exist", {}, ToolContext(), None)).ok


def test_client_tools_only_for_their_platform(cfg):
    from tools import build_registry

    r = build_registry(cfg)
    phone = {t.name for t in r.available(ToolContext(platform="android"))}
    ipad = {t.name for t in r.available(ToolContext(platform="ios"))}
    laptop = {t.name for t in r.available(ToolContext(platform="windows"))}
    assert "device_action" in phone and "device_action" in ipad and "device_action" not in laptop
    assert "remember" in laptop and "generate_image" in phone
    risky = {t.name for t in r.tools.values() if t.risk == CONFIRM}
    for name in ("delete_file", "move_file", "run_shell"):
        assert name in risky or name not in r.tools
    if "power" in r.tools:
        p = r.tools["power"]
        assert [p.risk_for({"action": a}) for a in ("lock", "sleep", "shutdown", "restart", "cancel_shutdown")] == [
            "safe", CONFIRM, CONFIRM, CONFIRM, "safe"]
    # same list for every device (prompt cache), but execution is still per-device
    assert r.stable_schemas() == r.stable_schemas()


async def test_device_action_rejected_on_laptop(cfg):
    from tools import build_registry

    r = build_registry(cfg)
    res = await r.execute("device_action", {"action": "flashlight_on"}, ToolContext(platform="windows"), None)
    assert not res.ok and "unavailable" in res.content
    sent = []

    async def emit(ev):
        sent.append(ev)

    res = await r.execute("device_action", {"action": "flashlight_on"}, ToolContext(platform="android", emit=emit), None)
    assert res.ok and sent[0]["action"]["kind"] == "torch"
    res = await r.execute("device_action", {"action": "shortcut", "target": "Max Timer", "text": "10"},
                          ToolContext(platform="ios", emit=emit), None)
    assert res.ok and sent[-1]["action"]["url"] == "shortcuts://run-shortcut?name=Max%20Timer&input=text&text=10"
