"""Per-device auth tokens. Only SHA-256 hashes are stored on disk."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass
class Device:
    name: str
    token_hash: str
    created: float
    last_seen: float = 0.0


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class DeviceRegistry:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._devices: dict[str, Device] = {}
        self._mtime = 0.0
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            self._devices = {}
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self._devices = {d["name"]: Device(**d) for d in raw.get("devices", [])}
            self._mtime = self.path.stat().st_mtime
        except (OSError, json.JSONDecodeError, TypeError, KeyError):
            self._devices = {}

    def _maybe_reload(self) -> None:
        # Tokens can be added by the CLI while the server runs.
        try:
            if self.path.exists() and self.path.stat().st_mtime != self._mtime:
                self._load()
        except OSError:
            pass

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"devices": [asdict(d) for d in self._devices.values()]}, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)
        self._mtime = self.path.stat().st_mtime

    def add(self, name: str) -> str:
        name = name.strip()
        if not name or len(name) > 40:
            raise ValueError("device name must be 1-40 characters")
        token = secrets.token_urlsafe(24)
        with self._lock:
            self._maybe_reload()
            self._devices[name] = Device(name=name, token_hash=_hash(token), created=time.time())
            self._save()
        return token

    def revoke(self, name: str) -> bool:
        with self._lock:
            self._maybe_reload()
            if self._devices.pop(name, None) is None:
                return False
            self._save()
            return True

    def list(self) -> list[Device]:
        with self._lock:
            self._maybe_reload()
            return list(self._devices.values())

    def verify(self, token: str | None) -> str | None:
        """Return the device name for a valid token, else None."""
        if not token:
            return None
        h = _hash(token)
        with self._lock:
            self._maybe_reload()
            for d in self._devices.values():
                if hmac.compare_digest(d.token_hash, h):
                    if time.time() - d.last_seen > 300:
                        d.last_seen = time.time()
                        try:
                            self._save()
                        except OSError:
                            pass
                    return d.name
        return None
