"""Load ComfyUI API-format workflow templates from /workflows and fill them in.

Template rules (kept tiny so the JSON stays copy-pasteable from ComfyUI's "Save (API)"):
  - a string value that is exactly "$name" is replaced by vars[name], keeping its type (int/float/str);
  - keys starting with "_" are MAX metadata and are stripped before sending;
  - a node with "_if": "name" is removed when vars[name] is empty. Links to its outputs are rewired using
    "_bypass": {"<output index>": "<input name>" | [node, output]} (e.g. a skipped LoRA passes model/clip
    straight through; a skipped GGUF loader falls back to the safetensors loader node);
  - nodes nothing links to any more (and that aren't outputs) are pruned.
"""
from __future__ import annotations

import copy
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from core.config import PROJECT_ROOT

WORKFLOWS_DIR = PROJECT_ROOT / "workflows"
OUTPUT_NODES = {"SaveImage", "PreviewImage"}


class TemplateError(Exception):
    pass


@lru_cache(maxsize=32)
def _load(path: str, mtime: float) -> dict[str, Any]:  # mtime busts the cache when the file is edited
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load(name: str, directory: Path = WORKFLOWS_DIR) -> dict[str, Any]:
    p = directory / f"{name}.json"
    if not p.exists():
        raise TemplateError(f"workflow template {p} not found")
    return copy.deepcopy(_load(str(p), p.stat().st_mtime))


def _sub(v: Any, vars: dict[str, Any], missing: set[str]) -> Any:
    if isinstance(v, str) and v.startswith("$") and v[1:].isidentifier():
        key = v[1:]
        if key not in vars:
            missing.add(key)
            return v
        return vars[key]
    if isinstance(v, list):
        return [_sub(x, vars, missing) for x in v]
    if isinstance(v, dict):
        return {k: _sub(x, vars, missing) for k, x in v.items()}
    return v


def _is_link(v: Any) -> bool:
    return isinstance(v, list) and len(v) == 2 and isinstance(v[0], str) and isinstance(v[1], int)


def fill(template: dict[str, Any], vars: dict[str, Any]) -> dict[str, Any]:
    nodes = {k: v for k, v in template.items() if not k.startswith("_")}
    # 1. drop conditional nodes, remembering how to bypass them
    bypass: dict[str, dict[str, Any]] = {}
    for nid, node in list(nodes.items()):
        cond = node.get("_if")
        if cond and not vars.get(cond):
            bypass[nid] = {k: (name if _is_link(name) else node["inputs"].get(name))
                           for k, name in (node.get("_bypass") or {}).items()}
            del nodes[nid]

    def resolve(link: list) -> list | None:
        seen = 0
        while link[0] in bypass:
            nxt = bypass[link[0]].get(str(link[1]))
            if not _is_link(nxt):
                return None
            link = nxt
            seen += 1
            if seen > 50:
                raise TemplateError("bypass loop in workflow")
        return link

    # 2. rewire links + substitute variables
    missing: set[str] = set()
    out: dict[str, Any] = {}
    for nid, node in nodes.items():
        inputs = {}
        for name, v in node["inputs"].items():
            if _is_link(v):
                r = resolve(v)
                if r is None:
                    raise TemplateError(f"node {nid}.{name} links to a removed node with no bypass")
                inputs[name] = r
            else:
                inputs[name] = _sub(v, vars, missing)
        out[nid] = {"class_type": node["class_type"], "inputs": inputs}
    if missing:
        raise TemplateError(f"workflow needs values for: {', '.join(sorted(missing))}")
    # 3. prune nodes nothing uses
    while True:
        used = {v[0] for n in out.values() for v in n["inputs"].values() if _is_link(v)}
        dead = [k for k, n in out.items() if k not in used and n["class_type"] not in OUTPUT_NODES]
        if not dead:
            break
        for k in dead:
            del out[k]
    # 4. sanity: every link points at a node that exists
    for nid, n in out.items():
        for name, v in n["inputs"].items():
            if _is_link(v) and v[0] not in out:
                raise TemplateError(f"node {nid}.{name} links to missing node {v[0]}")
    return out


def build(name: str, vars: dict[str, Any], directory: Path = WORKFLOWS_DIR) -> dict[str, Any]:
    return fill(load(name, directory), vars)


def sampler_nodes(workflow: dict[str, Any]) -> list[str]:
    return [k for k, n in workflow.items() if n["class_type"].startswith("KSampler") or
            n["class_type"] in ("SamplerCustom", "SamplerCustomAdvanced")]
