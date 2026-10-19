"""Volume, brightness, media keys and system stats on Windows."""
from __future__ import annotations

import shutil
import subprocess
import time

from tools.registry import Registry, ToolFailure, params

NO_WINDOW = 0x08000000
VK = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2}


def _endpoint():
    from pycaw.pycaw import AudioUtilities

    dev = AudioUtilities.GetSpeakers()
    if dev is None:
        raise ToolFailure("No speaker device found.")
    vol = getattr(dev, "EndpointVolume", None)  # pycaw >= 2024 wraps devices
    if vol is not None:
        return vol
    from ctypes import POINTER, cast

    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import IAudioEndpointVolume

    iface = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return cast(iface, POINTER(IAudioEndpointVolume))


def get_volume() -> tuple[int, bool]:
    v = _endpoint()
    return round(v.GetMasterVolumeLevelScalar() * 100), bool(v.GetMute())


def set_volume(level: int | None = None, change: int | None = None, mute: bool | None = None) -> str:
    if mute is not None and level is None and change is None:
        _endpoint().SetMute(1 if mute else 0, None)
        return "Muted." if mute else "Unmuted."
    if level is None and change is None:
        raise ToolFailure("Give a level (0-100), a change like +10 / -10, or mute true/false.")
    v = _endpoint()
    cur = round(v.GetMasterVolumeLevelScalar() * 100)
    new = level if level is not None else cur + (change or 0)
    new = max(0, min(100, int(new)))
    v.SetMasterVolumeLevelScalar(new / 100, None)
    if new > 0 and v.GetMute():
        v.SetMute(0, None)
    return f"Volume set to {new}%."


def set_brightness(level: int | None = None, change: int | None = None) -> str:
    import screen_brightness_control as sbc

    try:
        cur = sbc.get_brightness(display=0)
        cur = cur[0] if isinstance(cur, list) else cur
        new = level if level is not None else int(cur) + (change or 0)
        new = max(0, min(100, int(new)))
        sbc.set_brightness(new, display=0)
    except Exception as e:  # noqa: BLE001 - library raises various per-display errors
        raise ToolFailure(f"Couldn't change brightness: {e}") from e
    return f"Brightness set to {new}%."


def media_control(action: str) -> str:
    from tools.windows.winapi import press_vk

    if action not in VK:
        raise ToolFailure("action must be play_pause, next, previous or stop")
    press_vk(VK[action])
    return {"play_pause": "Toggled play/pause.", "next": "Next track.", "previous": "Previous track.",
            "stop": "Stopped playback."}[action]


def _gpu() -> dict | None:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        out = subprocess.run(
            [exe, "--query-gpu=name,temperature.gpu,utilization.gpu,memory.used,memory.total",
             "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=8, creationflags=NO_WINDOW)
        n, t, u, mu, mt = [p.strip() for p in out.stdout.strip().splitlines()[0].split(",")]
        return {"name": n, "temp_c": int(t), "util_pct": int(u), "vram_used_mb": int(mu), "vram_total_mb": int(mt)}
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        return None


def system_stats() -> dict:
    import psutil

    vm = psutil.virtual_memory()
    stats: dict = {
        "cpu_pct": psutil.cpu_percent(interval=0.4),
        "ram_used_gb": round(vm.used / 1024**3, 1),
        "ram_total_gb": round(vm.total / 1024**3, 1),
        "uptime_h": round((time.time() - psutil.boot_time()) / 3600, 1),
        "disks": {p.mountpoint: f"{psutil.disk_usage(p.mountpoint).free / 1024**3:.0f} GB free"
                  for p in psutil.disk_partitions() if "fixed" in p.opts or p.fstype},
    }
    bat = psutil.sensors_battery()
    if bat:
        stats["battery"] = {"pct": round(bat.percent), "plugged_in": bool(bat.power_plugged)}
    gpu = _gpu()
    if gpu:
        stats["gpu"] = gpu
    try:
        vol, muted = get_volume()
        stats["volume"] = {"pct": vol, "muted": muted}
    except Exception:  # noqa: BLE001
        pass
    return stats


def register(reg: Registry) -> None:
    lvl = {"type": "integer", "description": "absolute level 0-100"}
    chg = {"type": "integer", "description": "relative change, e.g. 10 or -10"}
    reg.tool("set_volume", "Set, change, mute or unmute the laptop volume.",
             params({"level": lvl, "change": chg, "mute": {"type": "boolean"}}))(set_volume)
    reg.tool("set_brightness", "Set or change the laptop screen brightness.",
             params({"level": lvl, "change": chg}))(set_brightness)
    reg.tool("media_control", "Control media playback on the laptop.",
             params({"action": {"type": "string", "enum": list(VK)}}, ["action"]))(media_control)
    reg.tool("system_stats", "Laptop CPU, RAM, battery, GPU temperature, disk space and volume.")(system_stats)
