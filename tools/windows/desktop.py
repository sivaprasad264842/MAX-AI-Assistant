"""Typing, hotkeys, screenshots, screen reading and browser tools."""
from __future__ import annotations

import base64
import io
import time
import urllib.parse
import webbrowser
from pathlib import Path

from tools.registry import Registry, ToolContext, ToolFailure, ToolResult, params

SEARCH_URL = "https://www.google.com/search?q="


def type_text(text: str) -> str:
    import pyautogui

    if not text:
        raise ToolFailure("Nothing to type.")
    if text.isascii():
        pyautogui.write(text, interval=0.01)
    else:  # pyautogui can't type non-ASCII; paste via clipboard and restore it
        import pyperclip

        old = None
        try:
            old = pyperclip.paste()
        except Exception:  # noqa: BLE001
            pass
        pyperclip.copy(text)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.15)
        if old is not None:
            pyperclip.copy(old)
    return f"Typed {len(text)} characters."


def hotkey(keys: str) -> str:
    import pyautogui

    parts = [k.strip().lower() for k in keys.replace(" ", "+").split("+") if k.strip()]
    alias = {"control": "ctrl", "windows": "win", "cmd": "win", "escape": "esc", "return": "enter", "del": "delete"}
    parts = [alias.get(p, p) for p in parts]
    bad = [p for p in parts if p not in pyautogui.KEYBOARD_KEYS]
    if not parts or bad:
        raise ToolFailure(f"Unknown key(s): {', '.join(bad) or keys}")
    pyautogui.hotkey(*parts)
    return f"Pressed {'+'.join(parts)}."


def grab_screen():
    from PIL import ImageGrab

    return ImageGrab.grab(all_screens=True)


def take_screenshot(ctx: ToolContext) -> ToolResult:
    media: Path = ctx.services.cfg.media_dir / "screenshots"
    media.mkdir(parents=True, exist_ok=True)
    img = grab_screen()
    p = media / f"screenshot_{time.strftime('%Y%m%d_%H%M%S')}.png"
    img.save(p)
    url = f"/media/screenshots/{p.name}"
    return ToolResult(True, f"Screenshot saved ({img.width}x{img.height}).", {"media": url})


async def read_screen(question: str, ctx: ToolContext) -> str:
    import asyncio

    def shot() -> str:
        img = grab_screen()
        img.thumbnail((1024, 1024))  # enough to read text; fewer image tokens = much faster on small GPUs
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=85)
        return base64.b64encode(buf.getvalue()).decode()

    b64 = await asyncio.to_thread(shot)
    return await ctx.services.vision(question or "Describe what is on the screen.", b64)


def open_url(url: str) -> str:
    u = url.strip()
    if not u.lower().startswith(("http://", "https://")):
        if " " in u or "." not in u:
            raise ToolFailure("That doesn't look like a web address.")
        u = "https://" + u
    webbrowser.open(u)
    return f"Opened {u}."


def web_search(query: str) -> str:
    webbrowser.open(SEARCH_URL + urllib.parse.quote_plus(query))
    return f"Searched the web for '{query}' in the browser."


def register(reg: Registry) -> None:
    reg.tool("type_text", "Type text into the focused window on the laptop.",
             params({"text": {"type": "string"}}, ["text"]), guard_when_tainted=True)(type_text)
    reg.tool("hotkey", "Press a keyboard shortcut on the laptop, e.g. 'ctrl+s', 'alt+tab', 'win+d'.",
             params({"keys": {"type": "string"}}, ["keys"]), guard_when_tainted=True)(hotkey)
    reg.tool("take_screenshot", "Take a screenshot of the laptop screen and save it to the gallery.")(take_screenshot)
    reg.tool("read_screen", "Look at the laptop screen and answer a question about it.",
             params({"question": {"type": "string"}}, ["question"]), untrusted_output=True)(read_screen)
    reg.tool("open_url", "Open a website in the laptop browser.",
             params({"url": {"type": "string"}}, ["url"]), guard_when_tainted=True)(open_url)
    reg.tool("web_search", "Open a search in the laptop's browser for the user to look at (you don't see the results; to answer a question yourself use search_internet).",
             params({"query": {"type": "string"}}, ["query"]), guard_when_tainted=True)(web_search)
