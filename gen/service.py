"""ImageService: one interface, several providers, automatic fallback.

    await service.generate(GenRequest(...), provider="auto", progress=cb) -> GenResult

provider: "auto" (configured order) | "local" | "cloud" (non-local providers in order) | a provider name.
Auto skips cloud providers in OFFLINE mode when images.cloud_requires_online is true (the default), so an
offline MAX never sends a prompt off the laptop. Choosing Cloud or a cloud provider explicitly is consent and
works in any mode.

The two content hard-blocks (gen/safety.py) run here on every request, for every provider. They are not
configurable.
"""
from __future__ import annotations

import logging
import random
from typing import Callable

from gen import safety
from gen.providers.base import ImageProvider
from gen.types import ContentBlocked, GenRequest, GenResult, ProgressFn, ProviderError, no_progress

log = logging.getLogger("max.images")
PROVIDER_CHOICES = ("auto", "local", "cloud")
LABELS = {"local": "this laptop"}


class ImageService:
    def __init__(self, providers: list[ImageProvider], order: list[str], *, is_online: Callable[[], bool],
                 cloud_requires_online: bool = True, ask: safety.AskFn | None = None) -> None:
        self.providers = {p.name: p for p in providers}
        self.order = [n for n in order if n in self.providers] + [n for n in self.providers if n not in order]
        self.is_online = is_online
        self.cloud_requires_online = cloud_requires_online
        self.ask = ask

    # ---- content rules ----------------------------------------------------
    async def check(self, prompt: str, *, edit_of_photo: bool = False) -> None:
        """Raises ContentBlocked. Call on the user's own words AND on any rewritten prompt."""
        await safety.check(prompt, edit_of_photo=edit_of_photo, ask=self.ask)

    # ---- provider selection ----------------------------------------------
    def candidates(self, choice: str = "auto") -> tuple[list[ImageProvider], list[str]]:
        """Providers to try, in order, plus notes about skipped ones."""
        choice = (choice or "auto").lower()
        notes: list[str] = []
        if choice == "auto":
            names = list(self.order)
        elif choice == "local":
            names = [n for n in self.order if self.providers[n].is_local]
        elif choice == "cloud":
            names = [n for n in self.order if not self.providers[n].is_local]
        elif choice in self.providers:
            names = [choice]
        else:
            raise ProviderError(choice, "not_configured",
                                f"unknown provider '{choice}' (use auto, local, cloud or {', '.join(self.order)})")
        out = []
        for n in names:
            p = self.providers[n]
            if choice == "auto" and not p.is_local and self.cloud_requires_online and not self.is_online():
                notes.append(f"{n} skipped (MAX is in offline mode)")
                continue
            out.append(p)
        return out, notes

    def status(self) -> list[dict]:
        rows = []
        for n in self.order:
            p = self.providers[n]
            ok, why = p.configured()
            rows.append({"name": n, "local": p.is_local, "configured": ok, "reason": why})
        return rows

    # ---- generate ---------------------------------------------------------
    async def generate(self, req: GenRequest, provider: str = "auto", progress: ProgressFn = no_progress,
                       *, edit_of_photo: bool = False, checked: bool = False) -> GenResult:
        if not checked:
            await self.check(req.prompt, edit_of_photo=edit_of_photo)
        if not req.seed:
            req.seed = random.randint(1, 2**31 - 1)
        cands, skipped = self.candidates(provider)
        attempts: list[str] = []
        for p in cands:
            ok, why = p.configured()
            if not ok:
                attempts.append(why)
                continue
            try:
                res = await p.generate(req, progress)
                res.extra["attempts"] = list(attempts)
                if attempts:
                    log.info("image made by %s after: %s", p.name, " | ".join(attempts))
                return res
            except ContentBlocked:
                raise
            except Exception as e:  # noqa: BLE001 - a provider bug must not stop the fallback chain
                if not isinstance(e, ProviderError):
                    log.exception("image provider %s raised unexpectedly", p.name)
                    e = ProviderError(p.name, "server", f"unexpected error: {type(e).__name__}: {e}")
                attempts.append(f"{LABELS.get(p.name, p.name)} {e.message}" if p.name in LABELS else str(e))
                log.warning("image provider %s failed (%s): %s", p.name, e.kind, e.message)
                if not e.should_fallback:
                    raise
                await progress(0.0, f"{p.name} failed, trying the next provider")
        attempts += skipped
        hint = ""
        if not self.is_online() and self.cloud_requires_online and provider == "auto" and any(
                not self.providers[n].is_local and self.providers[n].configured()[0] for n in self.order):
            hint = " Switch MAX to online mode (or pick Cloud) to allow the cloud fallback."
        raise ProviderError("images", "unavailable",
                            "No image provider worked. " + "; ".join(attempts or ["no providers configured"]) + "." + hint)
