"""Open / close / switch / list applications on Windows."""
from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
import time

from tools.matching import best, norm, score
from tools.registry import Registry, ToolFailure, params

log = logging.getLogger("max.tools.apps")
NO_WINDOW = 0x08000000

# Spoken name -> (launch command, process names for closing)
BUILTIN: dict[str, tuple[list[str] | str, list[str]]] = {
    "notepad": (["notepad.exe"], ["notepad.exe"]),
    "calculator": (["calc.exe"], ["CalculatorApp.exe", "calc.exe"]),
    "file explorer": (["explorer.exe"], []),
    "explorer": (["explorer.exe"], []),
    "files": (["explorer.exe"], []),
    "task manager": (["taskmgr.exe"], ["Taskmgr.exe"]),
    "settings": ("ms-settings:", ["SystemSettings.exe"]),
    "command prompt": (["cmd.exe", "/c", "start", "cmd.exe"], ["cmd.exe"]),
    "cmd": (["cmd.exe", "/c", "start", "cmd.exe"], ["cmd.exe"]),
    "powershell": (["cmd.exe", "/c", "start", "powershell.exe"], ["powershell.exe"]),
    "terminal": (["wt.exe"], ["WindowsTerminal.exe"]),
    "paint": (["mspaint.exe"], ["mspaint.exe"]),
    "snipping tool": ("ms-screenclip:", ["SnippingTool.exe"]),
    "control panel": (["control.exe"], []),
}
ALIASES = {
    "vs code": "Visual Studio Code", "vscode": "Visual Studio Code", "code": "Visual Studio Code",
    "visual studio code": "Visual Studio Code", "chrome": "Google Chrome", "google chrome": "Google Chrome",
    "edge": "Microsoft Edge", "browser": "Microsoft Edge", "word": "Word", "excel": "Excel",
    "powerpoint": "PowerPoint", "outlook": "Outlook", "teams": "Microsoft Teams", "whatsapp": "WhatsApp",
    "spotify": "Spotify", "discord": "Discord", "steam": "Steam", "vlc": "VLC media player",
    "store": "Microsoft Store", "camera": "Camera", "photos": "Photos", "clock": "Clock",
}
PROCESS_HINTS = {
    "visual studio code": ["Code.exe"], "google chrome": ["chrome.exe"], "microsoft edge": ["msedge.exe"],
    "word": ["WINWORD.EXE"], "excel": ["EXCEL.EXE"], "powerpoint": ["POWERPNT.EXE"], "spotify": ["Spotify.exe"],
    "discord": ["Discord.exe"], "vlc media player": ["vlc.exe"], "whatsapp": ["WhatsApp.exe", "WhatsApp.Root.exe"],
}


class StartApps:
    """Cached list of Start-menu apps (Win32 + Store) from Get-StartApps."""

    TTL = 600

    def __init__(self) -> None:
        self._apps: list[dict[str, str]] = []
        self._at = 0.0
        self._lock = threading.Lock()

    def get(self) -> list[dict[str, str]]:
        with self._lock:
            if self._apps and time.time() - self._at < self.TTL:
                return self._apps
            try:
                out = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                     "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
                    capture_output=True, timeout=30, creationflags=NO_WINDOW,
                )
                data = json.loads(out.stdout.decode("utf-8", "replace") or "[]")
                if isinstance(data, dict):
                    data = [data]
                self._apps = [{"name": d["Name"], "id": d["AppID"]} for d in data if d.get("Name") and d.get("AppID")]
                self._at = time.time()
            except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, KeyError) as e:
                log.warning("Get-StartApps failed: %s", e)
            return self._apps


START_APPS = StartApps()


def _launch(cmd: list[str] | str) -> None:
    if isinstance(cmd, str):
        os.startfile(cmd)  # type: ignore[attr-defined]
    else:
        subprocess.Popen(cmd, creationflags=NO_WINDOW if cmd[0] == "cmd.exe" else 0, close_fds=True)


def open_app(name: str) -> str:
    q = norm(name)
    if q in BUILTIN:
        _launch(BUILTIN[q][0])
        return f"Opened {name}."
    target = ALIASES.get(q, name)
    apps = START_APPS.get()
    hit = best(target, apps, key=lambda a: a["name"], threshold=0.55)
    if hit is None:
        raise ToolFailure(f"I couldn't find an app called '{name}'.")
    subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{hit['id']}"], close_fds=True)
    return f"Opened {hit['name']}."


def app_exists(name: str) -> bool:
    """Strict check used by the fast command parser (no loose fuzzy matches)."""
    q = norm(name)
    if len(q) < 2:
        return False
    if q in BUILTIN:
        return True
    target = ALIASES.get(q, name)
    return best(target, START_APPS.get(), key=lambda a: a["name"], threshold=0.75) is not None


def window_exists(name: str) -> bool:
    return len(norm(name)) >= 3 and bool(_matching_windows(name))


def _matching_windows(name: str):
    from tools.windows.winapi import list_windows

    q = norm(ALIASES.get(norm(name), name))
    procs = {p.lower() for p in PROCESS_HINTS.get(q, [])}
    procs |= {p.lower() for p in BUILTIN.get(norm(name), ("", []))[1]}
    wins = list_windows()
    hits = [w for w in wins if w.process.lower() in procs]
    if not hits:
        scored = [(max(score(name, w.process), score(name, w.title)), w) for w in wins]
        top = max((s for s, _ in scored), default=0)
        if top >= 0.6:
            hits = [w for s, w in scored if s >= top - 0.05]
    return hits


def close_app(name: str, all_windows: bool = False) -> str:
    """Gracefully close the front-most matching window (or all of them). Never force-kills."""
    from tools.windows.winapi import close_window

    hits = _matching_windows(name)  # EnumWindows order = front-most first
    if not hits:
        raise ToolFailure(f"No open window matches '{name}'.")
    targets = hits if all_windows else hits[:1]
    for w in targets:
        close_window(w.hwnd)
    if len(targets) == 1:
        rest = len(hits) - 1
        more = f" {rest} other {name} window(s) are still open." if rest else ""
        return f"Closed {targets[0].title[:60]}.{more}"
    return f"Closed {len(targets)} {name} windows."


def switch_window(name: str) -> str:
    from tools.windows.winapi import focus_window

    hits = _matching_windows(name)
    if not hits:
        raise ToolFailure(f"No open window matches '{name}'.")
    focus_window(hits[0].hwnd)
    return f"Switched to {hits[0].title}."


def list_running_apps() -> dict:
    from tools.windows.winapi import list_windows

    seen: dict[str, list[str]] = {}
    for w in list_windows():
        seen.setdefault(w.process.removesuffix(".exe") or "?", []).append(w.title[:80])
    return {"apps": [{"app": k, "windows": v[:3]} for k, v in sorted(seen.items())]}


def register(reg: Registry) -> None:
    reg.tool("open_app", "Open an application on the laptop by name.",
             params({"name": {"type": "string", "description": "App name, e.g. 'VS Code', 'Spotify'"}}, ["name"]),
             summary=lambda a: f"Open {a['name']}", guard_when_tainted=True)(open_app)
    reg.tool("close_app", "Close an app's front window on the laptop (apps can still ask to save).",
             params({"name": {"type": "string"},
                     "all_windows": {"type": "boolean", "description": "close every window of that app"}}, ["name"]), untrusted_output=True)(close_app)
    reg.tool("switch_window", "Bring a window to the front by app name or window title.",
             params({"name": {"type": "string"}}, ["name"]), untrusted_output=True)(switch_window)
    reg.tool("list_running_apps", "List apps with open windows on the laptop.", untrusted_output=True)(list_running_apps)
