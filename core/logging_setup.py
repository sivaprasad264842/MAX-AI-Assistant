"""Logging: console + rotating file in <data>/logs/max.log."""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path


def setup_logging(logs_dir: Path, level: int = logging.INFO, console: bool = True) -> None:
    logs_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    if getattr(root, "_max_configured", False):
        return
    root.setLevel(level)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S")
    fh = RotatingFileHandler(logs_dir / "max.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    if console and sys.stderr is not None:
        ch = logging.StreamHandler()
        ch.setFormatter(fmt)
        root.addHandler(ch)
    for noisy in ("httpx", "httpcore", "faster_whisper", "phonemizer", "urllib3", "PIL", "comtypes", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    root._max_configured = True  # type: ignore[attr-defined]
