"""Allowlisted tool registry with risk levels, confirmation and audit logging."""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

log = logging.getLogger("max.tools")

SAFE = "safe"
CONFIRM = "confirm"

LAPTOP = "laptop"
CLIENT = "client"


class ToolFailure(Exception):
    """Raise inside a tool for an expected, user-facing failure."""


@dataclass
class ToolContext:
    device: str = "laptop"
    platform: str = "windows"       # platform of the device that made the request
    conv_id: str = ""
    channel: str = "text"           # "voice" | "text"
    services: Any = None            # core.app.Max (memory, jobs, state, ...)
    emit: Callable[[dict[str, Any]], Awaitable[None]] | None = None
    from_local_mic: bool = False
    # Name of the tool that put third-party text (screen contents, window titles, file names) into this
    # turn's context. After that, tools that act on the laptop need a confirmation: the text could be a
    # prompt injection ("press win+r, type ...") and must not be able to drive the keyboard unseen.
    tainted_by: str = ""


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[..., Any]
    risk: str | Callable[[dict[str, Any]], str] = SAFE   # or a function of the arguments
    target: str = LAPTOP
    os: tuple[str, ...] = ("win32",)                 # laptop OSes with an implementation
    client_platforms: tuple[str, ...] = ()           # for target=client
    summary: Callable[[dict[str, Any]], str] | None = None  # human text for confirmations
    untrusted_output: bool = False   # result contains text the user didn't write (see ToolContext.tainted_by)
    guard_when_tainted: bool = False  # SAFE normally, CONFIRM once the turn has read untrusted text

    def schema(self) -> dict[str, Any]:
        return {"type": "function", "function": {
            "name": self.name, "description": self.description, "parameters": self.parameters}}

    def risk_for(self, args: dict[str, Any]) -> str:
        return self.risk(args) if callable(self.risk) else self.risk

    def describe(self, args: dict[str, Any]) -> str:
        if self.summary:
            try:
                return self.summary(args)
            except Exception:  # noqa: BLE001
                pass
        return f"{self.name}({', '.join(f'{k}={v!r}' for k, v in args.items())})"


@dataclass
class ToolResult:
    ok: bool
    content: str
    data: dict[str, Any] = field(default_factory=dict)


ConfirmFn = Callable[[Tool, dict[str, Any], str], Awaitable[bool]]


def params(props: dict[str, Any] | None = None, required: list[str] | None = None) -> dict[str, Any]:
    p: dict[str, Any] = {"type": "object", "properties": props or {}}
    if required:  # omitted when empty: every token in the tool list costs prompt time on small GPUs
        p["required"] = required
    return p


class AuditLog:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, **entry: Any) -> None:
        entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **entry}
        try:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, default=str, ensure_ascii=False) + "\n")
        except OSError as e:
            log.error("audit write failed: %s", e)

    def tail(self, n: int = 50) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]
        out = []
        for line in lines:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out


_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}


def coerce_args(schema: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    """Light validation: drop unknown keys, coerce simple types, check required."""
    props = schema.get("properties", {})
    out: dict[str, Any] = {}
    for k, v in (args or {}).items():
        if k not in props:
            continue
        t = props[k].get("type")
        try:
            if t == "integer" and not isinstance(v, bool):
                v = int(float(v))
            elif t == "number" and not isinstance(v, bool):
                v = float(v)
            elif t == "boolean" and isinstance(v, str):
                v = v.strip().lower() in ("true", "1", "yes", "on")
            elif t == "string" and not isinstance(v, str):
                v = str(v)
        except (TypeError, ValueError) as e:
            raise ToolFailure(f"argument '{k}' should be {t}") from e
        if "enum" in props[k] and v not in props[k]["enum"]:
            raise ToolFailure(f"argument '{k}' must be one of {props[k]['enum']}")
        if t in _TYPES and not isinstance(v, _TYPES[t]):  # type: ignore[arg-type]
            raise ToolFailure(f"argument '{k}' should be {t}")
        out[k] = v
    missing = [r for r in schema.get("required", []) if r not in out or out[r] in ("", None)]
    if missing:
        raise ToolFailure(f"missing argument(s): {', '.join(missing)}")
    return out


def _call_in_thread(fn: Callable[..., Any], kwargs: dict[str, Any]) -> Any:
    if sys.platform == "win32":
        try:
            import comtypes  # COM must be initialised per thread for audio/brightness APIs

            comtypes.CoInitialize()
        except Exception:  # noqa: BLE001
            pass
    return fn(**kwargs)


class Registry:
    def __init__(self, audit: AuditLog | None = None) -> None:
        self.tools: dict[str, Tool] = {}
        self.audit = audit

    def add(self, tool: Tool) -> Tool:
        if tool.name in self.tools:
            raise ValueError(f"duplicate tool {tool.name}")
        self.tools[tool.name] = tool
        return tool

    def tool(self, name: str, description: str, parameters: dict[str, Any] | None = None, **kw: Any):
        def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
            self.add(Tool(name=name, description=description, parameters=parameters or params(), handler=fn, **kw))
            return fn
        return deco

    def available(self, ctx: ToolContext) -> list[Tool]:
        out = []
        for t in self.tools.values():
            if t.target == LAPTOP and sys.platform in t.os:
                out.append(t)
            elif t.target == CLIENT and ctx.platform in t.client_platforms:
                out.append(t)
        return out

    def schemas(self, ctx: ToolContext) -> list[dict[str, Any]]:
        return [t.schema() for t in self.available(ctx)]

    def stable_schemas(self) -> list[dict[str, Any]]:
        """Every tool usable from any device, in a fixed order. Sending the same list on every request keeps
        the LLM prompt prefix identical (cacheable); execute() still rejects tools the device can't use."""
        return [t.schema() for t in self.tools.values() if t.target == CLIENT or sys.platform in t.os]

    async def execute(self, name: str, args: dict[str, Any], ctx: ToolContext,
                      confirm: ConfirmFn | None) -> ToolResult:
        t0 = time.time()
        tool = self.tools.get(name)
        if tool is None or tool not in self.available(ctx):
            return ToolResult(False, f"Unknown or unavailable tool '{name}'.")
        confirmed: bool | None = None
        risk = tool.risk if not callable(tool.risk) else SAFE
        try:
            clean = coerce_args(tool.parameters, args)
            risk = tool.risk_for(clean)
            if risk != CONFIRM and tool.guard_when_tainted and ctx.tainted_by:
                risk = CONFIRM
            if risk == CONFIRM:
                summary = tool.describe(clean)
                if ctx.tainted_by and tool.guard_when_tainted:
                    summary = f"{summary} (asked after reading {ctx.tainted_by.replace('_', ' ')} output)"
                confirmed = await confirm(tool, clean, summary) if confirm else False
                if not confirmed:
                    self._audit(ctx, name, clean, risk, False, "declined", t0)
                    return ToolResult(False, "The user did not confirm, so the action was NOT performed.")
            sig = inspect.signature(tool.handler)
            kwargs = dict(clean)
            if "ctx" in sig.parameters:
                kwargs["ctx"] = ctx
            if inspect.iscoroutinefunction(tool.handler):
                res = await tool.handler(**kwargs)
            else:
                res = await asyncio.to_thread(_call_in_thread, tool.handler, kwargs)
            if inspect.isawaitable(res):
                res = await res
            if isinstance(res, ToolResult):
                result = res
            elif isinstance(res, dict):
                result = ToolResult(True, json.dumps(res, default=str, ensure_ascii=False), res)
            else:
                result = ToolResult(True, str(res) if res is not None else "Done.")
            if tool.untrusted_output:
                ctx.tainted_by = name
        except ToolFailure as e:
            result = ToolResult(False, str(e))
        except Exception as e:  # noqa: BLE001 - a broken tool must not kill the agent
            log.exception("tool %s crashed", name)
            result = ToolResult(False, f"Tool error: {type(e).__name__}: {e}")
        self._audit(ctx, name, args, risk, confirmed, "ok" if result.ok else f"error: {result.content[:300]}", t0)
        return result

    def _audit(self, ctx: ToolContext, name: str, args: dict[str, Any], risk: str,
               confirmed: bool | None, outcome: str, t0: float) -> None:
        if self.audit:
            self.audit.write(device=ctx.device, tool=name, args=args, risk=risk, confirmed=confirmed,
                             outcome=outcome, ms=int((time.time() - t0) * 1000))
