"""Cross-platform tools: memory, mode, image generation."""
from __future__ import annotations

from tools.registry import Registry, ToolContext, ToolFailure, ToolResult, params

ALL_OS = ("win32", "linux", "darwin")


async def remember(fact: str, ctx: ToolContext) -> str:
    return await ctx.services.memory.remember(fact)


async def forget(what: str, ctx: ToolContext) -> str:
    removed = await ctx.services.memory.forget(what)
    if not removed:
        return "I had nothing matching that in memory."
    return "Forgot: " + "; ".join(removed)


async def list_memories(ctx: ToolContext) -> dict:
    facts = ctx.services.memory.facts()
    return {"facts": facts} if facts else {"facts": [], "note": "No saved facts yet."}


async def set_mode(mode: str, ctx: ToolContext) -> str:
    return await ctx.services.set_mode(mode, announce=False)


async def generate_image(prompt: str, ctx: ToolContext, width: int | None = None, height: int | None = None,
                         preset: str = "fast", aspect: str = "", count: int = 1, seed: int = 0,
                         provider: str = "auto", enhance: bool | None = None) -> ToolResult:
    from gen.types import ContentBlocked

    try:
        await ctx.services.images.check(prompt)  # refuse hard-blocked prompts right away, not in the background
    except ContentBlocked as e:
        raise ToolFailure(str(e)) from e
    job = await ctx.services.jobs.submit_image(prompt=prompt, ctx=ctx, width=width, height=height, preset=preset,
                                               aspect=aspect, count=count, seed=seed, provider=provider,
                                               enhance=enhance)
    return ToolResult(True, f"Image job {job.id} started ({job.preset}, {job.count} image(s)). Tell the user you're "
                            f"working on it and will say when it's ready ({job.ahead} job(s) ahead).", {"job": job.id})


async def edit_image(instruction: str, ctx: ToolContext, image: str = "", strength: float = 0.6) -> ToolResult:
    src = ctx.services.jobs.find_image(image)
    if src is None:
        raise ToolFailure("No image to edit yet. Generate one first or name a gallery image.")
    job = await ctx.services.jobs.submit_image(prompt=instruction, ctx=ctx, source=src,
                                               denoise=max(0.2, min(0.95, strength)))
    return ToolResult(True, f"Editing {src.name} (job {job.id}). Tell the user it's in progress.", {"job": job.id})


def register(reg: Registry) -> None:
    reg.tool("remember", "Save a fact about the user to long-term memory.",
             params({"fact": {"type": "string", "description": "the fact, in third person, e.g. 'User's sister is Anu'"}},
                    ["fact"]), os=ALL_OS, guard_when_tainted=True)(remember)
    reg.tool("forget", "Delete facts from long-term memory that match a description ('everything' clears all).",
             params({"what": {"type": "string"}}, ["what"]), os=ALL_OS)(forget)
    reg.tool("list_memories", "List everything saved in long-term memory about the user.", os=ALL_OS)(list_memories)
    reg.tool("set_mode", "Switch MAX between offline (all local) and online (may use free cloud models).",
             params({"mode": {"type": "string", "enum": ["offline", "online"]}}, ["mode"]), os=ALL_OS, guard_when_tainted=True)(set_mode)
    reg.tool("generate_image", "Generate images from a text description (runs in the background).",
             params({"prompt": {"type": "string", "description": "detailed visual description in English"},
                     "preset": {"type": "string", "enum": ["fast", "quality", "photoreal"]},
                     "aspect": {"type": "string", "enum": ["1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3"]},
                     "count": {"type": "integer", "description": "1-4"},
                     "provider": {"type": "string", "enum": ["auto", "local", "cloud"]},
                     "enhance": {"type": "boolean", "description": "expand the prompt with more detail"}}, ["prompt"]),
             os=ALL_OS)(generate_image)
    reg.tool("edit_image", "Change an existing image (default: the latest one) according to an instruction.",
             params({"instruction": {"type": "string", "description": "the full description of the desired result"},
                     "image": {"type": "string", "description": "gallery file name; empty = latest"},
                     "strength": {"type": "number", "description": "0.2 subtle .. 0.95 major change"}},
                    ["instruction"]), os=ALL_OS)(edit_image)
