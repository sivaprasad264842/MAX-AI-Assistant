"""Tool registry assembly."""
from __future__ import annotations

import logging
import sys
from typing import TYPE_CHECKING

from tools.registry import AuditLog, Registry

if TYPE_CHECKING:
    from core.config import Config

log = logging.getLogger("max.tools")


def build_registry(cfg: "Config") -> Registry:
    from tools import builtin, history, web
    from tools.clients import mobile

    reg = Registry(AuditLog(cfg.logs_dir / "audit.jsonl"))
    builtin.register(reg)
    mobile.register(reg)
    web.register(reg)
    history.register(reg)
    if sys.platform == "win32":
        from tools.windows import apps, desktop, files, power, system

        apps.register(reg)
        system.register(reg)
        desktop.register(reg)
        files.register(reg, cfg.tools.search_roots, cfg.tools.find_time_budget_s, cfg.data_dir / "notes")
        power.register(reg, cfg.scripts_dir)
    else:
        log.warning("Laptop control tools are only implemented for Windows; running with built-in tools only.")
    return reg
