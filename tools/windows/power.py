"""Lock / sleep / shutdown / restart, allowlisted scripts, and confirmed shell commands."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tools.registry import CONFIRM, SAFE, Registry, ToolFailure, params

NO_WINDOW = 0x08000000
SCRIPT_EXT = {".ps1", ".py", ".bat", ".cmd"}


def _run(cmd: list[str], timeout: float) -> str:
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired as e:
        raise ToolFailure(f"Timed out after {timeout:.0f}s.") from e
    out = (p.stdout or b"").decode("utf-8", "replace") + (p.stderr or b"").decode("utf-8", "replace")
    out = out.strip()
    if len(out) > 2000:
        out = out[:2000] + "\n...(truncated)"
    return f"Exit code {p.returncode}.\n{out}" if out else f"Exit code {p.returncode}."


def lock() -> str:
    from tools.windows.winapi import lock_workstation

    if not lock_workstation():
        raise ToolFailure("Couldn't lock the laptop.")
    return "Locked."


def sleep() -> str:
    # SetSuspendState(hibernate=False, force=True, disableWake=False)
    import ctypes

    ctypes.WinDLL("powrprof").SetSuspendState(False, True, False)
    return "Going to sleep."


def shutdown(delay_s: int = 15) -> str:
    _run(["shutdown.exe", "/s", "/t", str(max(5, delay_s))], 15)
    return f"Shutting down in {max(5, delay_s)} seconds. Say 'cancel shutdown' to stop it."


def restart(delay_s: int = 15) -> str:
    _run(["shutdown.exe", "/r", "/t", str(max(5, delay_s))], 15)
    return f"Restarting in {max(5, delay_s)} seconds. Say 'cancel shutdown' to stop it."


def cancel_shutdown() -> str:
    _run(["shutdown.exe", "/a"], 15)
    return "Cancelled the pending shutdown or restart."


def list_scripts(scripts_dir: Path) -> dict:
    if not scripts_dir.exists():
        return {"scripts": []}
    return {"scripts": sorted(p.name for p in scripts_dir.iterdir() if p.suffix.lower() in SCRIPT_EXT)}


def run_script(name: str, scripts_dir: Path, args: str = "") -> str:
    allowed = {p.name.lower(): p for p in scripts_dir.iterdir()} if scripts_dir.exists() else {}
    key = name.strip().lower()
    p = allowed.get(key) or next((allowed[k] for k in allowed if Path(k).stem == key), None)
    if p is None or p.suffix.lower() not in SCRIPT_EXT:
        raise ToolFailure(f"'{name}' is not in the allowlisted scripts folder. Available: "
                          f"{', '.join(list_scripts(scripts_dir)['scripts']) or 'none'}")
    extra = args.split() if args else []
    ext = p.suffix.lower()
    if ext == ".ps1":
        cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(p), *extra]
    elif ext == ".py":
        cmd = [sys.executable, str(p), *extra]
    else:
        cmd = ["cmd.exe", "/c", str(p), *extra]
    return _run(cmd, 120)


def run_shell(command: str) -> str:
    return _run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command], 60)


POWER_ACTIONS = {"lock": lock, "sleep": sleep, "shutdown": shutdown, "restart": restart, "cancel_shutdown": cancel_shutdown}
POWER_TEXT = {"sleep": "Put the laptop to sleep", "shutdown": "Shut down the laptop", "restart": "Restart the laptop"}


def power(action: str, delay_s: int = 15) -> str:
    fn = POWER_ACTIONS[action]
    return fn(delay_s) if action in ("shutdown", "restart") else fn()


def register(reg: Registry, scripts_dir: Path) -> None:
    reg.tool("power", "Lock, sleep, shut down or restart the laptop, or cancel a pending shutdown.",
             params({"action": {"type": "string", "enum": list(POWER_ACTIONS)},
                     "delay_s": {"type": "integer", "description": "shutdown/restart delay, default 15"}}, ["action"]),
             risk=lambda a: CONFIRM if a.get("action") in POWER_TEXT else SAFE,
             summary=lambda a: POWER_TEXT.get(a.get("action", ""), a.get("action", "")))(power)
    reg.tool("run_script", "Run one of the user's allowlisted automation scripts. Empty name = list them.",
             params({"name": {"type": "string"}, "args": {"type": "string"}}), guard_when_tainted=True)(
        lambda name="", args="": run_script(name, scripts_dir, args) if name.strip() else list_scripts(scripts_dir))
    reg.tool("run_shell", "Run an arbitrary PowerShell command on the laptop. Only when no other tool fits.",
             params({"command": {"type": "string"}}, ["command"]), risk=CONFIRM,
             summary=lambda a: f"Run PowerShell command: {a['command']}")(run_shell)
