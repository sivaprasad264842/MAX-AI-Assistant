"""Prompt enhancer: expand a short prompt into a detailed image prompt + negative prompt with MAX's local LLM.

The user's subject is kept; the enhancer only adds visual detail. Its output goes through the same hard
content blocks as the original prompt (gen/safety.py) before any image is made.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Awaitable, Callable

log = logging.getLogger("max.enhance")
CompleteFn = Callable[[str], Awaitable[str]]

STYLE = {
    "photoreal": "a real photograph: camera body, lens and focal length, aperture, lighting, time of day, "
                 "composition, film/colour grading, skin and material texture",
    "quality": "subject detail, setting, lighting, composition, colour palette, art style or medium, mood",
    "fast": "subject, setting, lighting, composition and style, kept short",
}


def build_instruction(prompt: str, preset: str, max_words: int) -> str:
    focus = STYLE.get(preset, STYLE["quality"])
    return (
        "You write prompts for an AI image generator. Rewrite the user's idea as ONE detailed visual prompt.\n"
        f"- Keep the user's subject, people, count, action and any style they asked for exactly; add {focus}.\n"
        "- Describe only what is visible. No story, no instructions, no quotation marks, no camera brand if it "
        "conflicts with the requested style.\n"
        "- Do not add nudity, sexual content, real people's names, children or text that the user did not ask for.\n"
        f"- At most {max_words} words, comma-separated phrases, most important first.\n"
        "- Also write a short negative prompt (things to avoid, e.g. blurry, deformed hands, watermark).\n"
        'Answer with JSON only: {"prompt": "...", "negative": "..."}\n\n'
        f"User idea: {prompt.strip()}"
    )


_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)


def parse(text: str, original: str, max_words: int) -> dict[str, str] | None:
    text = _THINK.sub("", text or "").strip()
    if not text:
        return None
    data = None
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        try:
            data = json.loads(m.group(0))
        except ValueError:
            data = None
    if isinstance(data, dict) and isinstance(data.get("prompt"), str):
        prompt, negative = data["prompt"], str(data.get("negative") or "")
    else:
        # Plain text answer: first non-empty line is the prompt.
        prompt, negative = next((ln for ln in text.splitlines() if ln.strip()), ""), ""
    prompt = re.sub(r"\s+", " ", prompt).strip().strip('"').strip()
    negative = re.sub(r"\s+", " ", negative).strip().strip('"').strip()
    for lead in ("prompt:", "image prompt:", "here is", "here's"):
        if prompt.lower().startswith(lead):
            prompt = prompt[len(lead):].lstrip(" :")
    words = prompt.split()
    if len(words) < 3:
        return None
    if len(words) > max_words * 1.3:
        prompt = " ".join(words[: int(max_words * 1.3)]).rstrip(",")
    return {"prompt": prompt, "negative": negative[:300], "original": original}


async def enhance(complete: CompleteFn, prompt: str, preset: str = "fast", *, long_encoder: bool = False,
                  timeout_s: float = 45) -> dict[str, str] | None:
    """None = keep the original prompt (LLM unavailable, too slow or useless answer)."""
    import asyncio

    max_words = 110 if long_encoder else 60   # SD1.5/SDXL CLIP reads only ~75 tokens
    try:
        text = await asyncio.wait_for(complete(build_instruction(prompt, preset, max_words)), timeout=timeout_s)
    except Exception as e:  # noqa: BLE001 - enhancement is optional
        log.warning("prompt enhancer unavailable: %s", e)
        return None
    out = parse(text, prompt, max_words)
    if out is None:
        log.info("prompt enhancer gave no usable prompt; using the original")
    return out
