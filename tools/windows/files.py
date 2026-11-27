"""File tools: find, open, notes, move (confirm), delete to Recycle Bin (confirm)."""
from __future__ import annotations

import fnmatch
import os
import re
import shutil
import time
from pathlib import Path

from tools.registry import CONFIRM, Registry, ToolFailure, ToolResult, params

SKIP_DIRS = {"node_modules", ".git", "appdata", "$recycle.bin", "windows", "program files", "program files (x86)",
             "programdata", ".venv", "venv", "__pycache__", "system volume information", ".cache", "site-packages",
             "comfyui", "models"}
# Anything Windows runs (or follows to something it runs) when "opened". Shortcuts (.lnk/.url) can point at
# any program with any arguments, so they count too. PATHEXT is added at call time.
EXEC_EXT = {".exe", ".bat", ".cmd", ".ps1", ".psm1", ".psd1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".msi",
            ".msp", ".scr", ".com", ".pif", ".hta", ".reg", ".lnk", ".url", ".cpl", ".msc", ".jar", ".py", ".pyw",
            ".pyz", ".appref-ms", ".application", ".settingcontent-ms", ".library-ms", ".search-ms", ".scf", ".inf",
            ".gadget", ".xll", ".diagcab", ".mde", ".chm", ".sct", ".ws", ".sh"}


def _is_exec(p: Path) -> bool:
    pathext = {e.strip().lower() for e in os.environ.get("PATHEXT", "").split(";") if e.strip()}
    return p.suffix.lower() in EXEC_EXT | pathext


def _is_remote(path: str) -> bool:
    r"""UNC/device paths: opening \\host\share\x makes Windows sign in to that host (leaks the NTLM hash)."""
    return path.strip().strip('"').replace("/", "\\").startswith("\\\\")


def resolve(path: str) -> Path:
    p = Path(os.path.expandvars(os.path.expanduser(path.strip().strip('"'))))
    if not p.is_absolute():
        p = Path.home() / p
    return p


def find_file(name: str, roots: list[str], budget_s: float, limit: int = 8) -> ToolResult:
    q = name.strip().lower()
    if not q:
        raise ToolFailure("Give part of a file name.")
    pattern = q if any(c in q for c in "*?") else None
    words = [w for w in re.split(r"[\s_\-.]+", q) if w]
    deadline = time.monotonic() + budget_s
    hits: list[tuple[float, str]] = []
    timed_out = False
    home = str(Path.home()).lower()
    for root in roots:
        base = resolve(root)
        # Roots are ordered most-likely first; once the user folders produced a match,
        # skip whole-drive roots (slow) instead of burning the time budget.
        if hits and not str(base).lower().startswith(home):
            break
        if not base.exists():
            continue
        stack = [str(base)]
        while stack:
            if time.monotonic() > deadline:
                timed_out = True
                break
            d = stack.pop()
            try:
                with os.scandir(d) as it:
                    for e in it:
                        n = e.name.lower()
                        try:
                            if e.is_dir(follow_symlinks=False):
                                if n not in SKIP_DIRS and not n.startswith("."):
                                    stack.append(e.path)
                                    if all(w in n for w in words) and not pattern:
                                        hits.append((e.stat().st_mtime, e.path + os.sep))
                                continue
                            ok = fnmatch.fnmatch(n, pattern) if pattern else all(w in n for w in words)
                            if ok:
                                hits.append((e.stat().st_mtime, e.path))
                        except OSError:
                            continue
            except OSError:
                continue
        if timed_out:
            break
    paths = [p for _, p in sorted(set(hits), reverse=True)[:limit]]
    if not paths:
        more = "" if not timed_out else " (searched as much as time allowed)"
        return ToolResult(True, f"No files matching '{name}' found{more}.", {"results": []})
    lines = [f"{i}. {Path(p.rstrip(os.sep)).name} - in {Path(p.rstrip(os.sep)).parent}" for i, p in enumerate(paths, 1)]
    head = f"Found {len(paths)} match{'es' if len(paths) > 1 else ''} for '{name}', newest first:"
    return ToolResult(True, head + "\n" + "\n".join(lines), {"results": paths})


def open_file(path: str) -> str:
    p = resolve(path)
    if _is_remote(path) or _is_remote(str(p)):
        raise ToolFailure("Network paths can't be opened this way.")
    if not p.exists():
        raise ToolFailure(f"{p} doesn't exist.")
    if _is_exec(p):
        raise ToolFailure("That's a program or script. Use open_app or run_script instead.")
    os.startfile(str(p))  # type: ignore[attr-defined]
    return f"Opened {p.name}."


def create_note(title: str, text: str, notes_dir: Path) -> str:
    notes_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^\w\- ]+", "", title).strip()[:60] or "note"
    p = notes_dir / f"{time.strftime('%Y-%m-%d')} {safe}.md"
    new = not p.exists()
    with open(p, "a", encoding="utf-8") as f:
        if new:
            f.write(f"# {title.strip()}\n\n")
        f.write(f"{text.strip()}\n\n")
    return f"{'Saved' if new else 'Added to'} note '{title}' at {p}."


def move_file(source: str, destination: str) -> str:
    src, dst = resolve(source), resolve(destination)
    if not src.exists():
        raise ToolFailure(f"{src} doesn't exist.")
    if dst.is_dir():
        dst = dst / src.name
    if dst.exists():
        raise ToolFailure(f"{dst} already exists; not overwriting.")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    return f"Moved to {dst}."


def delete_file(path: str) -> str:
    from send2trash import send2trash

    p = resolve(path)
    if not p.exists():
        raise ToolFailure(f"{p} doesn't exist.")
    if len(p.parts) <= 2:
        raise ToolFailure("Refusing to delete a drive root or top-level folder.")
    send2trash(str(p))
    return f"Moved {p.name} to the Recycle Bin."


def register(reg: Registry, roots: list[str], budget_s: float, notes_dir: Path) -> None:
    reg.tool("find_file", "Search the laptop's user folders for files or folders by name.",
             params({"name": {"type": "string", "description": "part of the name, or a glob like *.pdf"}}, ["name"]), untrusted_output=True)(
        lambda name: find_file(name, roots, budget_s))
    reg.tool("open_file", "Open a file or folder on the laptop with its default app.",
             params({"path": {"type": "string"}}, ["path"]), guard_when_tainted=True)(open_file)
    reg.tool("create_note", "Save a text note on the laptop.",
             params({"title": {"type": "string"}, "text": {"type": "string"}}, ["title", "text"]))(
        lambda title, text: create_note(title, text, notes_dir))
    reg.tool("move_file", "Move or rename a file/folder on the laptop.",
             params({"source": {"type": "string"}, "destination": {"type": "string"}}, ["source", "destination"]),
             risk=CONFIRM, summary=lambda a: f"Move {a['source']} to {a['destination']}")(move_file)
    reg.tool("delete_file", "Delete a file/folder on the laptop (goes to the Recycle Bin).",
             params({"path": {"type": "string"}}, ["path"]),
             risk=CONFIRM, summary=lambda a: f"Move {a['path']} to the Recycle Bin")(delete_file)
