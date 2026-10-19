"""Make CUDA libraries (cuBLAS 12, cuDNN 9) findable for CTranslate2 / faster-whisper on Windows.

They come either from pip packages (nvidia-cublas-cu12, nvidia-cudnn-cu12) in this venv, or from
the PyTorch install inside ComfyUI's venv, so no separate CUDA toolkit is needed.
"""
from __future__ import annotations

import logging
import os
import site
import sys
from pathlib import Path

log = logging.getLogger("max.cuda")
_done: list[str] | None = None


def add_cuda_dirs(extra: list[Path] | None = None) -> list[str]:
    global _done
    if _done is not None:
        return _done
    _done = []
    if sys.platform != "win32":
        return _done
    cands: list[Path] = []
    for sp in site.getsitepackages() + [site.getusersitepackages()]:
        for sub in ("nvidia/cublas/bin", "nvidia/cudnn/bin", "nvidia/cuda_runtime/bin", "nvidia/cuda_nvrtc/bin"):
            cands.append(Path(sp) / sub)
    cands += extra or []
    for p in cands:
        if p.is_dir() and (any(p.glob("cublas64_12.dll")) or any(p.glob("cudnn*64_9.dll"))):
            try:
                os.add_dll_directory(str(p))
            except OSError:
                continue
            os.environ["PATH"] = str(p) + os.pathsep + os.environ.get("PATH", "")
            _done.append(str(p))
    if _done:
        log.info("CUDA libraries from: %s", "; ".join(_done))
    return _done
