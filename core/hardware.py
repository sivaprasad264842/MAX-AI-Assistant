"""Hardware detection and model-profile selection."""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING, Sequence

if TYPE_CHECKING:
    from core.config import Profile

NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


@dataclass
class GPU:
    name: str
    vram_gb: float
    driver: str = ""


@dataclass
class HardwareInfo:
    os: str
    cpu: str
    cores: int
    threads: int
    ram_gb: float
    gpus: list[GPU] = field(default_factory=list)

    @property
    def best_vram_gb(self) -> float:
        return max((g.vram_gb for g in self.gpus), default=0.0)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["best_vram_gb"] = self.best_vram_gb
        return d


def _nvidia_gpus() -> list[GPU]:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return []
    try:
        out = subprocess.run(
            [exe, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    gpus = []
    for line in out.stdout.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 2:
            try:
                gpus.append(GPU(parts[0], round(float(parts[1]) / 1024, 1), parts[2] if len(parts) > 2 else ""))
            except ValueError:
                continue
    return gpus


def _cpu_name() -> str:
    if sys.platform == "win32":
        try:
            import winreg

            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            return str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).strip()
        except OSError:
            pass
    return platform.processor() or platform.machine()


@lru_cache(maxsize=1)
def probe() -> HardwareInfo:
    import psutil

    return HardwareInfo(
        os=f"{platform.system()} {platform.release()} ({platform.version()})",
        cpu=_cpu_name(),
        cores=psutil.cpu_count(logical=False) or 1,
        threads=psutil.cpu_count(logical=True) or 1,
        ram_gb=round(psutil.virtual_memory().total / 1024**3, 1),
        gpus=_nvidia_gpus(),
    )


def select_profile(profiles: Sequence["Profile"], hw: HardwareInfo) -> "Profile":
    """Pick the biggest profile whose VRAM requirement fits. Low RAM caps it one step down."""
    ordered = sorted(profiles, key=lambda p: p.min_vram_gb, reverse=True)
    vram = hw.best_vram_gb
    for i, p in enumerate(ordered):
        if p.min_vram_gb <= vram:
            # Models spill into RAM during image jobs; under 12 GB RAM step down one tier.
            if hw.ram_gb < 12 and p.min_vram_gb > 0 and i + 1 < len(ordered):
                return ordered[i + 1]
            return p
    return ordered[-1]


def disk_free_gb(path: str) -> float:
    p = path
    while p and not os.path.exists(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    try:
        return round(shutil.disk_usage(p or ".").free / 1024**3, 1)
    except OSError:
        return 0.0
