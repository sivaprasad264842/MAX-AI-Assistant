"""ComfyUI HTTP client + process manager (started on demand, stopped when idle)."""
from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import urlparse

import httpx

log = logging.getLogger("max.comfy")
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
ProgressFn = Callable[[float, str], Awaitable[None]]


class ComfyError(Exception):
    """kind: not_installed | start_failed | crashed | oom | timeout | rejected | server | cancelled"""

    def __init__(self, message: str, kind: str = "server") -> None:
        super().__init__(message)
        self.kind = kind


def _classify(msg: str) -> str:
    m = msg.lower()
    if "out of memory" in m or "outofmemory" in m or "cuda error: out of memory" in m or "allocation on device" in m:
        return "oom"
    return "server"


async def _no_progress(_: float, __: str) -> None:
    return None


def _ws_connect(url: str):  # noqa: ANN202
    try:
        from websockets.asyncio.client import connect  # websockets >= 13
    except ImportError:  # pragma: no cover - older websockets
        from websockets import connect  # type: ignore[no-redef]
    return connect(url, max_size=None, open_timeout=5, ping_interval=None)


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
                raise ComfyError(f"ComfyUI is not installed at {self.dir}. Run setup\\install.ps1.", "not_installed")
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
                    raise ComfyError(f"ComfyUI exited (code {proc.returncode}); see logs/comfyui.log", "start_failed")
                if self.proc is not proc:
                    raise ComfyError("ComfyUI was stopped while starting.", "start_failed")
                if await self.alive():
                    log.info("ComfyUI ready in %.0fs", time.time() - t0)
                    return
                await asyncio.sleep(1.5)
            raise ComfyError("ComfyUI did not start in time; see logs/comfyui.log", "start_failed")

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
                raise ComfyError(f"ComfyUI has no '{node['class_type']}' node - update ComfyUI or install the "
                                 "custom node it needs.", "rejected")
            for name, s in (spec.get("input", {}).get("required") or {}).items():
                if name in node["inputs"]:
                    continue
                opts = s[1] if len(s) > 1 and isinstance(s[1], dict) else {}
                if "default" in opts:
                    node["inputs"][name] = opts["default"]
                elif isinstance(s[0], list) and s[0]:
                    node["inputs"][name] = s[0][0]

    def has_node(self, class_type: str) -> bool | None:
        """None = unknown (node info not loaded yet)."""
        return None if self._info is None else class_type in self._info

    async def list_models(self, folder: str) -> list[str]:
        """Files ComfyUI sees in models/<folder> (checkpoints, loras, upscale_models...)."""
        try:
            r = await self.http.get(f"{self.url}/models/{folder}", timeout=10)
            return list(r.json()) if r.status_code == 200 else []
        except (httpx.HTTPError, ValueError):
            return []

    async def _queue(self, workflow: dict[str, Any]) -> str:
        r = await self.http.post(f"{self.url}/prompt", json={"prompt": workflow, "client_id": self.client_id})
        if r.status_code != 200:
            try:
                err = r.json()
                msg = err.get("error", {}).get("message", "") + " " + str(err.get("node_errors", ""))[:400]
            except ValueError:
                msg = r.text[:400]
            raise ComfyError(f"ComfyUI rejected the workflow: {msg.strip()}", "rejected")
        return r.json()["prompt_id"]

    def _check_alive(self) -> None:
        if self.proc is not None and self.proc.poll() is not None:
            raise ComfyError("ComfyUI crashed while generating (often out of memory). See logs/comfyui.log",
                             "crashed")

    async def interrupt(self, prompt_id: str | None = None) -> None:
        """Stop the running prompt (and drop it from the queue if it hasn't started)."""
        try:
            if prompt_id:
                await self.http.post(f"{self.url}/queue", json={"delete": [prompt_id]}, timeout=5)
            await self.http.post(f"{self.url}/interrupt", json={"prompt_id": prompt_id} if prompt_id else {},
                                 timeout=5)
        except httpx.HTTPError:
            pass

    async def _outputs(self, pid: str, wait_s: float = 10) -> list[bytes]:
        t0 = time.time()
        while True:
            try:
                h = (await self.http.get(f"{self.url}/history/{pid}")).json()
            except (httpx.HTTPError, ValueError):
                h = {}
            entry = h.get(pid)
            if entry:
                status = entry.get("status", {})
                if status.get("status_str") == "error":
                    msgs = [m for m in status.get("messages", []) if m and m[0] == "execution_error"]
                    detail = msgs[0][1].get("exception_message", "") if msgs else ""
                    raise ComfyError(f"Generation failed: {detail.strip()[:300] or 'unknown error'}", _classify(detail))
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
                    return images
                if status.get("completed"):
                    raise ComfyError("Generation finished without an image.", "server")
            if time.time() - t0 > wait_s:
                return []
            await asyncio.sleep(0.5)

    async def execute(self, workflow: dict[str, Any], progress: ProgressFn = _no_progress,
                      timeout: float = 600) -> list[bytes]:
        """Queue a workflow, report live progress from ComfyUI's websocket, return every output image.

        Cancelling the calling task interrupts the prompt inside ComfyUI too."""
        self.touch()
        await self._complete(workflow)
        samplers = [k for k, n in workflow.items() if n["class_type"].startswith("KSampler")
                    or n["class_type"] in ("SamplerCustom", "SamplerCustomAdvanced")]
        ws_url = self.url.replace("http", "ws", 1) + f"/ws?clientId={self.client_id}"
        pid: str | None = None
        try:
            try:
                ws_cm = _ws_connect(ws_url)
                ws = await ws_cm.__aenter__()
            except Exception as e:  # noqa: BLE001 - websocket unavailable: fall back to polling
                log.warning("ComfyUI websocket unavailable (%s); polling for progress instead", e)
                ws_cm = ws = None
            try:
                pid = await self._queue(workflow)
                await progress(0.0, "queued")
                deadline = time.time() + timeout
                done: set[str] = set()
                current: str | None = None
                finished = False
                while time.time() < deadline and not finished:
                    self._check_alive()
                    if ws is None:
                        imgs = await self._outputs(pid, wait_s=1.0)
                        if imgs:
                            self.touch()
                            return imgs
                        continue
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                    except asyncio.TimeoutError:
                        continue
                    except Exception as e:  # noqa: BLE001 - websocket closed: ComfyUI died or restarted
                        self._check_alive()
                        raise ComfyError("ComfyUI closed the connection mid-image (it probably crashed, often "
                                         "out of memory). See logs/comfyui.log", "crashed") from e
                    if isinstance(raw, (bytes, bytearray)):
                        continue  # binary preview frames
                    try:
                        m = json.loads(raw)
                    except ValueError:
                        continue
                    t, d = m.get("type"), m.get("data") or {}
                    if d.get("prompt_id") not in (None, pid):
                        continue
                    if t == "execution_cached":
                        done.update(n for n in d.get("nodes", []) if n in samplers)
                    elif t == "executing":
                        if current in samplers:
                            done.add(current)
                        current = d.get("node")
                        if current is None and d.get("prompt_id") == pid:
                            finished = True
                        elif current is not None:
                            cls = workflow.get(current, {}).get("class_type", "")
                            if cls.startswith("CheckpointLoader") or cls in ("UNETLoader", "UnetLoaderGGUF"):
                                await progress(0.0, "loading model")
                            elif cls.startswith("VAEDecode"):
                                await progress(0.97, "decoding")
                    elif t == "progress" and d.get("max"):
                        n = max(1, len(samplers))
                        frac = (len(done) + d["value"] / d["max"]) / n
                        stage = f"step {d['value']}/{d['max']}" + (f" (pass {len(done) + 1}/{n})" if n > 1 else "")
                        await progress(min(0.96, frac), stage)
                    elif t == "execution_success":
                        finished = True
                    elif t == "execution_error":
                        msg = str(d.get("exception_message", "")).strip()
                        kind = _classify(msg + " " + str(d.get("exception_type", "")))
                        raise ComfyError(f"Generation failed: {msg[:300] or 'unknown error'}", kind)
                    elif t == "execution_interrupted":
                        raise ComfyError("Generation was interrupted.", "cancelled")
                if not finished and ws is not None:
                    raise ComfyError(f"ComfyUI took longer than {timeout:.0f}s.", "timeout")
                if ws is None:
                    raise ComfyError(f"ComfyUI took longer than {timeout:.0f}s.", "timeout")
                images = await self._outputs(pid)
                if not images:
                    raise ComfyError("ComfyUI finished but returned no image.", "server")
                self.touch()
                return images
            finally:
                if ws_cm is not None:
                    try:
                        await ws_cm.__aexit__(None, None, None)
                    except Exception:  # noqa: BLE001
                        pass
        except asyncio.CancelledError:
            await self.interrupt(pid)
            raise
        except (httpx.HTTPError, OSError) as e:
            raise ComfyError(f"Lost the connection to ComfyUI ({type(e).__name__}); it probably crashed "
                             "(often out of memory). See logs/comfyui.log", "crashed") from e
        except ComfyError as e:
            if e.kind in ("timeout", "cancelled"):
                await self.interrupt(pid)
            raise
        finally:
            self.touch()

    async def run(self, workflow: dict[str, Any], timeout: float = 600) -> list[bytes]:
        """Back-compatible wrapper (no progress)."""
        return await self.execute(workflow, timeout=timeout)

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
