"""Actions that run on the phone / iPad that sent the request.

A browser app can't control other apps directly, so these send a "client action" to the device:
it opens an app link (Android) or an Apple Shortcut (iPad), toggles the torch, or shares media.
"""
from __future__ import annotations

import urllib.parse

from tools.matching import norm
from tools.registry import CLIENT, Registry, ToolContext, ToolFailure, params

ANDROID_APPS = {
    "youtube": "https://www.youtube.com/", "youtube music": "https://music.youtube.com/",
    "whatsapp": "whatsapp://send", "spotify": "spotify:", "maps": "geo:0,0?q=", "google maps": "geo:0,0?q=",
    "gmail": "googlegmail:///", "instagram": "instagram://app", "telegram": "tg://", "phone": "tel:",
    "dialer": "tel:", "messages": "sms:", "play store": "market://search?q=", "chrome": "googlechrome://navigate?url=about:blank",
    "twitter": "twitter://", "x": "twitter://", "netflix": "nflx://", "settings": "intent:#Intent;action=android.settings.SETTINGS;end",
}
IOS_APPS = {
    "music": "music://", "apple music": "music://", "youtube": "youtube://", "spotify": "spotify:",
    "maps": "maps://", "shortcuts": "shortcuts://", "mail": "mailto:", "facetime": "facetime://",
    "notes": "mobilenotes://", "calendar": "calshow://", "photos": "photos-redirect://", "whatsapp": "whatsapp://",
    "telegram": "tg://", "instagram": "instagram://app", "files": "shareddocuments://", "safari": "x-web-search://",
    "netflix": "nflx://", "messages": "sms:", "podcasts": "podcasts://", "books": "ibooks://",
}


async def _send(ctx: ToolContext, action: dict) -> None:
    if ctx.emit is None:
        raise ToolFailure("No connected device to send that to.")
    await ctx.emit({"type": "client_action", "action": action})


async def phone_open(app: str, ctx: ToolContext, query: str = "") -> str:
    url = ANDROID_APPS.get(norm(app))
    if url is None:
        raise ToolFailure(f"I can't open '{app}' from the browser app. Known: {', '.join(sorted(ANDROID_APPS))}.")
    if query and url.endswith("q="):
        url += urllib.parse.quote(query)
    await _send(ctx, {"kind": "open_url", "url": url, "label": f"Open {app}"})
    return f"Sent 'open {app}' to the phone."


async def ipad_open(app: str, ctx: ToolContext) -> str:
    url = IOS_APPS.get(norm(app))
    if url is None:
        raise ToolFailure(f"iPadOS only lets me open apps with link support. Known: {', '.join(sorted(IOS_APPS))}.")
    await _send(ctx, {"kind": "open_url", "url": url, "label": f"Open {app}"})
    return f"Sent 'open {app}' to the iPad."


async def run_shortcut(name: str, ctx: ToolContext, text: str = "") -> str:
    url = "shortcuts://run-shortcut?name=" + urllib.parse.quote(name)
    if text:
        url += "&input=text&text=" + urllib.parse.quote(text)
    await _send(ctx, {"kind": "open_url", "url": url, "label": f"Run shortcut '{name}'"})
    return f"Asked the iPad to run the '{name}' shortcut."


async def flashlight(on: bool, ctx: ToolContext) -> str:
    await _send(ctx, {"kind": "torch", "on": bool(on), "label": "Flashlight " + ("on" if on else "off")})
    return f"Flashlight {'on' if on else 'off'} sent to the phone (needs camera permission)."


async def call_number(number: str, ctx: ToolContext) -> str:
    digits = "".join(c for c in number if c.isdigit() or c == "+")
    if len(digits) < 3:
        raise ToolFailure("That isn't a phone number.")
    await _send(ctx, {"kind": "open_url", "url": f"tel:{digits}", "label": f"Call {digits}"})
    return f"Opened the dialer with {digits}. The user presses call."


async def share_media(file: str, ctx: ToolContext) -> str:
    p = ctx.services.jobs.find_image(file)
    if p is None:
        raise ToolFailure("No such image in the gallery.")
    await _send(ctx, {"kind": "share", "url": f"/media/images/{p.name}", "label": f"Share {p.name}"})
    return "Share sheet ready on the device."


ACTIONS = ["open_app", "flashlight_on", "flashlight_off", "call", "shortcut", "share"]


async def device_action(action: str, ctx: ToolContext, target: str = "", text: str = "") -> str:
    """One tool for everything that runs on the phone/iPad the user is talking from."""
    ios = ctx.platform == "ios"
    if action == "open_app":
        return await (ipad_open(target, ctx) if ios else phone_open(target, ctx, text))
    if action in ("flashlight_on", "flashlight_off"):
        if ios:
            raise ToolFailure("The iPad web app can't control a flashlight.")
        return await flashlight(action == "flashlight_on", ctx)
    if action == "call":
        return await call_number(target, ctx)
    if action == "shortcut":
        if not ios:
            raise ToolFailure("Apple Shortcuts only exist on the iPad.")
        return await run_shortcut(target, ctx, text)
    if action == "share":
        return await share_media(target, ctx)
    raise ToolFailure(f"Unknown device action {action}.")


def register(reg: Registry) -> None:
    reg.tool("device_action",
             "(phone/iPad) Act on the phone or iPad the user is talking from: open_app (target=app, text=search), "
             "flashlight_on/off (phone), call (target=number), shortcut (iPad; target=shortcut name, text=input; "
             "'Max Timer' text=minutes, 'Max Music', 'Max Focus' text=on/off), share (target=gallery file, empty=latest).",
             params({"action": {"type": "string", "enum": ACTIONS}, "target": {"type": "string"},
                     "text": {"type": "string"}}, ["action"]),
             target=CLIENT, client_platforms=("android", "ios"), guard_when_tainted=True)(device_action)
