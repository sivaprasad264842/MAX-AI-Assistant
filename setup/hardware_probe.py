"""Print detected hardware and the model profile MAX will use.

Usage:  .venv\\Scripts\\python setup\\hardware_probe.py [--json]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config import get_config  # noqa: E402
from core.hardware import disk_free_gb, probe  # noqa: E402


def main() -> int:
    cfg = get_config()
    hw = probe()
    prof = cfg.active_profile()
    if "--json" in sys.argv:
        print(json.dumps({"hardware": hw.to_dict(), "profile": prof.model_dump()}, indent=2))
        return 0
    print(f"OS     : {hw.os}")
    print(f"CPU    : {hw.cpu} ({hw.cores} cores / {hw.threads} threads)")
    print(f"RAM    : {hw.ram_gb} GB")
    for g in hw.gpus or []:
        print(f"GPU    : {g.name}  {g.vram_gb} GB VRAM  driver {g.driver}")
    if not hw.gpus:
        print("GPU    : no NVIDIA GPU found (CPU profile)")
    print(f"Disk   : {disk_free_gb(str(cfg.data_dir))} GB free at {cfg.data_dir}")
    print()
    print(f"Profile: {prof.name}")
    print(f"  brain  : {prof.llm} (ctx {prof.llm_ctx})")
    print(f"  vision : {prof.vision}")
    print(f"  speech : whisper {prof.stt.model} on {prof.stt.device} ({prof.stt.compute_type})")
    print(f"  images : {prof.image} @ {prof.image_size}px")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
