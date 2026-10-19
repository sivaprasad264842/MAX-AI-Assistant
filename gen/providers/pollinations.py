"""POLLINATIONS provider: fast cloud fallback (gen.pollinations.ai).

Checked against the live API on 2026-10-19:
  GET {base}/image/{url-encoded prompt}?model=&width=&height=&seed=   Authorization: Bearer <key>
  - a key is REQUIRED for generation (401 without one); get one at https://enter.pollinations.ai
  - 402 = key/account budget used up; 429 = rate limited (Retry-After)
  - models: GET {base}/image/models (no key needed). Default "zimage" = tongyi-mai/z-image-turbo (free tier).
  - nologo / negative_prompt / enhance are not in the current API docs, so they are not sent.
"""
from __future__ import annotations

import time
from urllib.parse import quote

import httpx

from core.config import PollinationsCfg
from gen.providers.base import snap
from gen.types import GenRequest, GenResult, ProgressFn, ProviderError


class PollinationsProvider:
    name = "pollinations"
    is_local = False

    def __init__(self, cfg: PollinationsCfg, http: httpx.AsyncClient | None = None) -> None:
        self.cfg = cfg
        self.http = http or httpx.AsyncClient(timeout=httpx.Timeout(cfg.timeout_s, connect=10))

    def configured(self) -> tuple[bool, str]:
        if not self.cfg.api_key:
            return False, f"pollinations: no {self.cfg.key_env} in .env (get a free key at enter.pollinations.ai)"
        return True, ""

    async def generate(self, req: GenRequest, progress: ProgressFn) -> GenResult:
        if req.source_image or req.upscale:
            raise ProviderError(self.name, "not_configured", "editing/upscaling local images is local-only")
        key = self.cfg.api_key
        if not key:
            raise ProviderError(self.name, "not_configured", f"no {self.cfg.key_env} in .env")
        model = req.model or self.cfg.model
        w, h = snap(req.width, 16), snap(req.height, 16)
        params = {"model": model, "width": w, "height": h, "seed": req.seed}
        url = f"{self.cfg.base_url.rstrip('/')}/image/{quote(req.prompt, safe='')}"
        await progress(0.1, "sent to Pollinations")
        t0 = time.time()
        try:
            r = await self.http.get(url, params=params, headers={"Authorization": f"Bearer {key}"},
                                    timeout=self.cfg.timeout_s, follow_redirects=True)
        except httpx.TimeoutException as e:
            raise ProviderError(self.name, "timeout", f"no answer in {self.cfg.timeout_s:.0f}s") from e
        except httpx.HTTPError as e:
            raise ProviderError(self.name, "unavailable", f"network error: {e}") from e
        ctype = r.headers.get("content-type", "")
        if r.status_code == 200 and ctype.startswith("image/"):
            await progress(1.0, "done")
            return GenResult(image=r.content, provider=self.name, model=model, seed=req.seed, width=w, height=h,
                             seconds=round(time.time() - t0, 1), mime=ctype.split(";")[0])
        msg = _error_message(r)
        if r.status_code == 401:
            raise ProviderError(self.name, "rejected", f"key rejected ({msg}). Check {self.cfg.key_env} in .env")
        if r.status_code == 402:
            raise ProviderError(self.name, "rate_limited", f"out of credits ({msg})")
        if r.status_code == 429:
            ra = r.headers.get("retry-after")
            raise ProviderError(self.name, "rate_limited", f"rate limited{f', retry in {ra}s' if ra else ''}")
        if r.status_code in (400, 403, 422):
            raise ProviderError(self.name, "rejected", f"refused the request ({r.status_code}: {msg})")
        if r.status_code >= 500:
            raise ProviderError(self.name, "server", f"server error {r.status_code}: {msg}")
        raise ProviderError(self.name, "bad_response", f"unexpected answer {r.status_code} {ctype}: {msg}")

    async def close(self) -> None:
        await self.http.aclose()


def _error_message(r: httpx.Response) -> str:
    try:
        d = r.json()
        e = d.get("error")
        if isinstance(e, dict):
            return str(e.get("message") or e.get("code") or d)[:200]
        return str(e or d.get("message") or d)[:200]
    except ValueError:
        return r.text[:200]
