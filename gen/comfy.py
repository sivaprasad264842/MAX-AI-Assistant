"""ComfyUI HTTP client + process manager (started on demand, stopped when idle)."""
from __future__ import annotations

import asyncio
import logging
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

log = logging.getLogger("max.comfy")
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class ComfyError(Exception):
    pass


class Comfy:
    def __init__(self, url: str, comfy_dir: Path, extra_args: list[str], logs_dir: Path, idle_min: float) -> None:
        self.url = url.rstrip("/")
        self.dir = comfy_dir
        self.args = extra_args
        self.logs_dir = logs_dir
        self.idle_s = idle_min * 60
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(60, connect=3))
        self.proc: subprocess.Popen | None = None
        self.last_used = time.time()
        self.client_id = uuid.uuid4().hex
        self._start_lock = asyncio.Lock()
        self._info: dict[str, Any] | None = None
        self.busy = 0  # jobs currently starting/using ComfyUI; the idle watcher never stops it while > 0

    def touch(self) -> None:
        self.last_used = time.time()

    def idle_expired(self) -> bool:
        return self.busy == 0 and time.time() - self.last_used > self.idle_s

    @property
    def pid_file(self) -> Path:
        return self.logs_dir / "comfyui.pid"

    def kill_stale(self) -> None:
        """A ComfyUI left running by a previous MAX (crash / killed) would hold VRAM forever: stop it."""
        try:
            pid = int(self.pid_file.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return
        try:
            import psutil

            p = psutil.Process(pid)
            if "main.py" in " ".join(p.cmdline()) and str(self.dir).lower() in (p.cwd() or "").lower():
                log.info("stopping ComfyUI left over from a previous run (pid %s)", pid)
                p.terminate()
                p.wait(10)
        except Exception:  # noqa: BLE001 - already gone / access denied
            pass
        self.pid_file.unlink(missing_ok=True)

    @property
    def python(self) -> Path:
        win = self.dir / ".venv" / "Scripts" / "python.exe"
        return win if win.exists() else self.dir / ".venv" / "bin" / "python"

    def installed(self) -> bool:
        return (self.dir / "main.py").exists() and self.python.exists()

    async def alive(self) -> bool:
        try:
            r = await self.http.get(f"{self.url}/system_stats", timeout=3)
            return r.status_code == 200
        except httpx.HTTPError:
            return False

    async def ensure_running(self, timeout: float = 180) -> None:
        async with self._start_lock:
            # Starting counts as use. Without this, a ComfyUI started long after the previous job looked
            # "idle for hours" to idle_watch(), which stopped it mid-boot (the 'NoneType has no poll' bug).
            self.touch()
            if await self.alive():
                return
            if not self.installed():
                raise ComfyError(f"ComfyUI is not installed at {self.dir}. Run setup\\install.ps1.")
            proc = self.proc
            if proc is None or proc.poll() is not None:
                port = urlparse(self.url).port or 8188
                cmd = [str(self.python), "main.py", "--listen", "127.0.0.1", "--port", str(port), *self.args]
                self.logs_dir.mkdir(parents=True, exist_ok=True)
                logf = open(self.logs_dir / "comfyui.log", "ab")  # noqa: SIM115 - owned by the child process
                log.info("starting ComfyUI: %s", " ".join(cmd))
                proc = subprocess.Popen(cmd, cwd=str(self.dir), stdout=logf, stderr=subprocess.STDOUT,
                                        creationflags=NO_WINDOW)
                self.proc = proc
                self.pid_file.write_text(str(proc.pid), encoding="utf-8")
            t0 = time.time()
            while time.time() - t0 < timeout:
                if proc.poll() is not None:
                    raise ComfyError(f"ComfyUI exited (code {proc.returncode}); see logs/comfyui.log")
                if self.proc is not proc:
                    raise ComfyError("ComfyUI was stopped while starting.")
                if await self.alive():
                    log.info("ComfyUI ready in %.0fs", time.time() - t0)
                    return
                await asyncio.sleep(1.5)
            raise ComfyError("ComfyUI did not start in time; see logs/comfyui.log")

    async def upload(self, path: Path) -> str:
        with open(path, "rb") as f:
            files = {"image": (path.name, f.read(), "image/png")}
        r = await self.http.post(f"{self.url}/upload/image", files=files, data={"overwrite": "true"})
        r.raise_for_status()
        d = r.json()
        return f"{d['subfolder']}/{d['name']}" if d.get("subfolder") else d["name"]

    async def _complete(self, workflow: dict[str, Any]) -> None:
        """Fill required inputs that newer ComfyUI versions added, using their declared defaults."""
        if self._info is None:
            try:
                self._info = (await self.http.get(f"{self.url}/object_info", timeout=60)).json()
            except (httpx.HTTPError, ValueError) as e:
                log.warning("couldn't read ComfyUI node info: %s", e)
                return
        for node in workflow.values():
            spec = self._info.get(node["class_type"])
            if spec is None:
                raise ComfyError(f"ComfyUI has no '{node['class_type']}' node - update ComfyUI.")
            for name, s in (spec.get("input", {}).get("required") or {}).items():
                if name in node["inputs"]:
                    continue
                opts = s[1] if len(s) > 1 and isinstance(s[1], dict) else {}
                if "default" in opts:
                    node["inputs"][name] = opts["default"]
                elif isinstance(s[0], list) and s[0]:
                    node["inputs"][name] = s[0][0]

    async def run(self, workflow: dict[str, Any], timeout: float = 600) -> list[bytes]:
        """Queue a workflow and return the bytes of every output image."""
        self.last_used = time.time()
        await self._complete(workflow)
        r = await self.http.post(f"{self.url}/prompt", json={"prompt": workflow, "client_id": self.client_id})
        if r.status_code != 200:
            try:
                err = r.json()
                msg = err.get("error", {}).get("message", "") + " " + str(err.get("node_errors", ""))[:400]
            except ValueError:
                msg = r.text[:400]
            raise ComfyError(f"ComfyUI rejected the workflow: {msg.strip()}")
        pid = r.json()["prompt_id"]
        t0 = time.time()
        while time.time() - t0 < timeout:
            await asyncio.sleep(1.0)
            if self.proc is not None and self.proc.poll() is not None:
                raise ComfyError("ComfyUI crashed while generating (out of memory?). See logs/comfyui.log")
            try:
                h = (await self.http.get(f"{self.url}/history/{pid}")).json()
            except (httpx.HTTPError, ValueError):
                continue
            if pid not in h:
                continue
            entry = h[pid]
            status = entry.get("status", {})
            if status.get("status_str") == "error":
                msgs = [m for m in status.get("messages", []) if m and m[0] == "execution_error"]
                detail = msgs[0][1].get("exception_message", "") if msgs else ""
                raise ComfyError(f"Generation failed: {detail.strip()[:300] or 'unknown error'}")
            if not status.get("completed", True) and not entry.get("outputs"):
                continue
            images = []
            for node in entry.get("outputs", {}).values():
                for im in node.get("images", []):
                    if im.get("type") != "output":
                        continue
                    v = await self.http.get(f"{self.url}/view", params={
                        "filename": im["filename"], "subfolder": im.get("subfolder", ""), "type": "output"})
                    v.raise_for_status()
                    images.append(v.content)
            if images:
                self.last_used = time.time()
                return images
            if status.get("completed"):
                raise ComfyError("Generation finished without an image.")
        raise ComfyError("Image generation timed out.")

    async def free(self) -> None:
        """Release VRAM for the LLM but keep the model cached in RAM, so the next job doesn't re-read it
        from disk. ComfyUI exits completely after idle_shutdown_min, freeing the RAM too."""
        try:
            await self.http.post(f"{self.url}/free", json={"unload_models": True, "free_memory": False}, timeout=20)
        except httpx.HTTPError:
            pass

    async def idle_watch(self) -> None:
        """Stop a ComfyUI we started once it has been idle, releasing its VRAM/RAM."""
        while True:
            await asyncio.sleep(30)
            if self.proc is not None and self.proc.poll() is None and self.idle_expired():
                log.info("stopping idle ComfyUI")
                self.stop()

    def stop(self) -> None:
        self._info = None  # re-read node info next time (ComfyUI may have been updated)
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            self.pid_file.unlink(missing_ok=True)
        self.proc = None

    async def close(self) -> None:
        self.stop()
        await self.http.aclose()
