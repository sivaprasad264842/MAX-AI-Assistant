"""Small persistent key/value state (mode, last backup, ...) stored as JSON."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

OFFLINE = "offline"
ONLINE = "online"


class State:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._data: dict[str, Any] = {}
        if path.exists():
            try:
                self._data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                self._data = {}

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self._data[key] = value
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)

    @property
    def mode(self) -> str:
        m = self.get("mode", OFFLINE)
        return m if m in (OFFLINE, ONLINE) else OFFLINE

    @mode.setter
    def mode(self, value: str) -> None:
        if value not in (OFFLINE, ONLINE):
            raise ValueError(f"bad mode {value!r}")
        self.set("mode", value)
