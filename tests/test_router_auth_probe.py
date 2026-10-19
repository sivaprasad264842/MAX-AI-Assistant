from core.auth import DeviceRegistry
from core.config import Profile
from core.hardware import GPU, HardwareInfo, select_profile
from core.state import OFFLINE, ONLINE, State
from llm.router import Router, is_complex


class P:
    def __init__(self, name, local, ok=True):
        self.name, self.is_local, self.ok = name, local, ok

    def available(self):
        return self.ok


def test_router_modes():
    local, cloud = P("local", True), P("gemini", False)
    r = Router([local], [cloud], "smart")
    hard = "Explain how a transformer neural network works step by step"
    assert r.plan(hard, OFFLINE) == [local]                  # offline never leaves the laptop
    assert r.plan(hard, ONLINE) == [cloud, local]            # online: cloud first, local fallback
    assert r.plan("open spotify", ONLINE) == [local]         # commands stay local
    r2 = Router([local], [P("gemini", False, ok=False)], "always")
    assert r2.plan(hard, ONLINE) == [local]                  # cooling-down provider skipped
    assert Router([local], [cloud], "always").plan("hi", ONLINE) == [cloud, local]


def test_is_complex():
    assert is_complex("Write a python function that parses dates")
    assert not is_complex("hi there")
    assert not is_complex("set volume to 30")


def test_device_tokens(tmp_path):
    reg = DeviceRegistry(tmp_path / "devices.json")
    tok = reg.add("phone")
    assert reg.verify(tok) == "phone"
    assert reg.verify("wrong") is None and reg.verify(None) is None
    assert tok not in (tmp_path / "devices.json").read_text()  # only hashes on disk
    # a second registry (e.g. the CLI) sees changes
    assert DeviceRegistry(tmp_path / "devices.json").verify(tok) == "phone"
    assert reg.revoke("phone") and reg.verify(tok) is None


def test_state_mode(tmp_path):
    s = State(tmp_path / "s.json")
    assert s.mode == OFFLINE
    s.mode = ONLINE
    assert State(tmp_path / "s.json").mode == ONLINE


def test_profile_selection():
    profiles = [Profile(name="big", min_vram_gb=11.5), Profile(name="mid", min_vram_gb=7.5),
                Profile(name="small", min_vram_gb=3.5), Profile(name="cpu", min_vram_gb=0)]

    def hw(vram, ram=16):
        return HardwareInfo("os", "cpu", 6, 12, ram, [GPU("g", vram)] if vram else [])

    assert select_profile(profiles, hw(4.0)).name == "small"      # GTX 1650
    assert select_profile(profiles, hw(8.0)).name == "mid"
    assert select_profile(profiles, hw(24.0)).name == "big"
    assert select_profile(profiles, hw(0)).name == "cpu"
    assert select_profile(profiles, hw(8.0, ram=8)).name == "small"  # low RAM steps down
