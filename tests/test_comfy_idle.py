"""Regression: idle_watch must never stop a ComfyUI that a job is starting or using.

The bug (logs 2026-10-19): last_used was only set by run(), so a ComfyUI started hours after the
previous job looked idle, idle_watch stopped it mid-boot, and ensure_running crashed with
"'NoneType' object has no attribute 'poll'"."""
import time

from gen.comfy import Comfy


def make(tmp_path):
    c = Comfy("http://127.0.0.1:1", tmp_path, [], tmp_path, idle_min=3)
    c.last_used = time.time() - 6 * 3600  # previous job hours ago
    return c


async def test_starting_counts_as_use(tmp_path):
    c = make(tmp_path)
    assert c.idle_expired()
    try:
        await c.ensure_running(timeout=0.1)   # not installed -> raises, but must touch first
    except Exception:  # noqa: BLE001
        pass
    assert not c.idle_expired()


def test_busy_blocks_idle_stop(tmp_path):
    c = make(tmp_path)
    c.busy = 1
    assert not c.idle_expired()
    c.busy = 0
    assert c.idle_expired()


async def test_stop_during_boot_gives_clean_error(tmp_path, monkeypatch):
    """Even if something stops ComfyUI while it boots, the error is a ComfyError, not AttributeError."""
    import pytest

    from gen.comfy import ComfyError

    c = make(tmp_path)
    (tmp_path / "main.py").write_text("")
    monkeypatch.setattr(Comfy, "installed", lambda self: True)

    class FakeProc:
        pid, returncode = 1, None
        def poll(self): return None
        def terminate(self): pass
        def wait(self, timeout=None): return 0

    import gen.comfy as mod
    monkeypatch.setattr(mod.subprocess, "Popen", lambda *a, **k: FakeProc())
    calls = {"n": 0}

    async def alive(self):
        calls["n"] += 1
        if calls["n"] == 2:
            self.stop()          # simulate the idle watcher firing mid-boot
        return False
    monkeypatch.setattr(Comfy, "alive", alive)
    monkeypatch.setattr(mod.asyncio, "sleep", lambda s: _noop())
    with pytest.raises(ComfyError):
        await c.ensure_running(timeout=2)


async def _noop():
    return None
