"""HUGGING FACE provider: optional third fallback (Inference Providers, free monthly credits).

POST {base}/{model}  json {"inputs": prompt, "parameters": {...}}  Authorization: Bearer <HF_TOKEN>
Returns raw image bytes. 503 = model loading/unavailable.
"""
from __future__ import annotations

import time

import httpx

from core.config import HFProviderCfg
from gen.providers.base import snap
from gen.providers.pollinations import _error_message
from gen.types import GenRequest, GenResult, ProgressFn, ProviderError


class HuggingFaceProvider:
    name = "huggingface"
    is_local = False

    def __init__(self, cfg: HFProviderCfg, http: httpx.AsyncClient | None = None) -> None:
        self.cfg = cfg
        self.http = http or httpx.AsyncClient(timeout=httpx.Timeout(cfg.timeout_s, connect=10))

    def configured(self) -> tuple[bool, str]:
        if not self.cfg.api_key:
            return False, f"huggingface: no {self.cfg.key_env} in .env"
        return True, ""

    async def generate(self, req: GenRequest, progress: ProgressFn) -> GenResult:
        if req.source_image or req.upscale:
            raise ProviderError(self.name, "not_configured", "editing/upscaling local images is local-only")
        key = self.cfg.api_key
        if not key:
            raise ProviderError(self.name, "not_configured", f"no {self.cfg.key_env} in .env")
        model = req.model or self.cfg.model
        w, h = snap(req.width, 16), snap(req.height, 16)
        parameters: dict = {"width": w, "height": h, "seed": req.seed}
        if req.steps:
            parameters["num_inference_steps"] = req.steps
        if req.negative_prompt and "flux" not in model.lower():  # FLUX ignores/rejects negative prompts
            parameters["negative_prompt"] = req.negative_prompt
        await progress(0.1, "sent to Hugging Face")
        t0 = time.time()
        try:
            r = await self.http.post(f"{self.cfg.base_url.rstrip('/')}/{model}",
                                     json={"inputs": req.prompt, "parameters": parameters},
                                     headers={"Authorization": f"Bearer {key}", "Accept": "image/png"},
                                     timeout=self.cfg.timeout_s)
        except httpx.TimeoutException as e:
            raise ProviderError(self.name, "timeout", f"no answer in {self.cfg.timeout_s:.0f}s") from e
        except httpx.HTTPError as e:
            raise ProviderError(self.name, "unavailable", f"network error: {e}") from e
        ctype = r.headers.get("content-type", "")
        if r.status_code == 200 and ctype.startswith("image/"):
            await progress(1.0, "done")
            return GenResult(image=r.content, provider=self.name, model=model, seed=req.seed, width=w, height=h,
                             steps=req.steps, seconds=round(time.time() - t0, 1), mime=ctype.split(";")[0])
        msg = _error_message(r)
        kind = {401: "rejected", 402: "rate_limited", 403: "rejected", 429: "rate_limited",
                503: "unavailable"}.get(r.status_code, "server" if r.status_code >= 500 else "bad_response")
        raise ProviderError(self.name, kind, f"{r.status_code}: {msg}")

    async def close(self) -> None:
        await self.http.aclose()
