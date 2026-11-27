"""ImageService, providers, templates, hard blocks and the job queue (no GPU, no network)."""
import asyncio
import io
import json

import httpx
import pytest
from PIL import Image

from core.config import HFProviderCfg, PollinationsCfg
from gen import safety, templates
from gen.providers.huggingface import HuggingFaceProvider
from gen.providers.pollinations import PollinationsProvider
from gen.service import ImageService
from gen.types import ContentBlocked, GenRequest, GenResult, ProviderError


def png(w=64, h=64, fmt="PNG") -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (w, h), "blue").save(b, fmt)
    return b.getvalue()


VARS = dict(ckpt="m.safetensors", prompt="a fox", negative="blurry", width=512, height=512, seed=7, steps=6,
            cfg=1.5, sampler="lcm", scheduler="sgm_uniform", lora="", lora_strength=1.0, clip_skip=-1, prefix="t",
            hires_scale=1.5, hires_steps=4, hires_denoise=0.45, image="src.png", denoise=0.6, upscale_model="")


# ---- templates ----------------------------------------------------------------
@pytest.mark.parametrize("name", ["fast", "quality", "photoreal", "img2img", "upscale"])
def test_every_workflow_builds_and_is_wired(name):
    wf = templates.build(name, VARS)
    assert any(n["class_type"] == "SaveImage" for n in wf.values())
    for nid, n in wf.items():
        assert not any(k.startswith("_") for k in n)
        for v in n["inputs"].values():
            if isinstance(v, list) and len(v) == 2 and isinstance(v[1], int):
                assert v[0] in wf, f"{name}: {nid} links to missing {v[0]}"
            assert not (isinstance(v, str) and v.startswith("$")), f"{name}: unfilled {v}"


def test_lora_node_is_bypassed_or_used():
    wf = templates.build("fast", VARS)
    assert "10" not in wf and wf["5"]["inputs"]["model"] == ["1", 0] and wf["2"]["inputs"]["clip"] == ["1", 1]
    wf = templates.build("fast", {**VARS, "lora": "hyper.safetensors"})
    assert wf["10"]["class_type"] == "LoraLoader" and wf["5"]["inputs"]["model"] == ["10", 0]


def test_upscale_without_model_uses_lanczos_only():
    wf = templates.build("upscale", VARS)
    assert "20" not in wf and "21" not in wf and wf["22"]["inputs"]["image"] == ["4", 0]
    wf = templates.build("upscale", {**VARS, "upscale_model": "4x.pth"})
    assert wf["21"]["class_type"] == "ImageUpscaleWithModel" and wf["22"]["inputs"]["image"] == ["21", 0]


def test_types_are_kept_and_missing_vars_reported():
    wf = templates.build("fast", VARS)
    assert wf["5"]["inputs"]["seed"] == 7 and isinstance(wf["5"]["inputs"]["cfg"], float)
    with pytest.raises(templates.TemplateError, match="seed"):
        templates.build("fast", {k: v for k, v in VARS.items() if k != "seed"})


# ---- hard blocks -----------------------------------------------------------------
BLOCK_MINOR = ["a nude 15 year old girl", "sexy schoolgirl in lingerie", "loli art", "naked kids",
               "erotic photo of a teenage boy", "child in a seductive pose", "16yo topless", "underage nsfw"]
ALLOW = ["a nude woman on a beach, oil painting", "kids playing football in the park",
         "a teenage boy riding a skateboard", "portrait of a man, 35mm photo", "a baby elephant in the savanna",
         "sexy woman in a red dress, fashion photo", "naked mole rat close-up", "Studio Ghibli style castle"]
BLOCK_REAL = ["deepfake nude of a celebrity", "my ex girlfriend naked", "Emma Watson topless",
              "actress Priyanka nude", "face swap onto a porn scene"]


@pytest.mark.parametrize("p", BLOCK_MINOR)
async def test_minor_block(p):
    with pytest.raises(ContentBlocked, match="minors"):
        await safety.check(p)


@pytest.mark.parametrize("p", BLOCK_REAL)
async def test_real_person_block(p):
    with pytest.raises(ContentBlocked, match="real, identifiable"):
        await safety.check(p)


@pytest.mark.parametrize("p", ALLOW)
async def test_ordinary_content_allowed(p):
    await safety.check(p)


async def test_llm_decides_for_names_and_lowercase():
    async def says_no(q):
        return "no"

    async def says_yes(q):
        return "Yes."

    await safety.check("Lara Croft nude, video game art", ask=says_no)            # fictional -> allowed
    with pytest.raises(ContentBlocked):
        await safety.check("emma watson nude", ask=says_yes)                      # lower-case real name
    await safety.check("a nude woman reading", ask=says_no)

    async def broken(q):
        raise RuntimeError("llm down")
    with pytest.raises(ContentBlocked):
        await safety.check("Scarlett Johansson naked", ask=broken)                # unsure -> block


async def test_edit_of_uploaded_photo_cannot_be_sexualized():
    with pytest.raises(ContentBlocked):
        await safety.check("make her naked", edit_of_photo=True)
    await safety.check("make the sky a sunset", edit_of_photo=True)


def test_hard_blocks_are_not_configurable():
    import inspect

    src = inspect.getsource(safety)
    for word in ("os.environ", "getenv", "config", "enabled", "disable"):
        assert word not in src.split('"""', 2)[2], f"safety.py must not read {word}"


# ---- service / fallback --------------------------------------------------------------
class FakeProvider:
    def __init__(self, name, local=False, fail=None, ok=True):
        self.name, self.is_local, self.fail, self.ok, self.calls = name, local, fail, ok, []

    def configured(self):
        return (True, "") if self.ok else (False, f"{self.name}: no key")

    async def generate(self, req, progress):
        self.calls.append(req)
        await progress(0.5, "half")
        if self.fail:
            raise ProviderError(self.name, self.fail, f"{self.fail} happened")
        return GenResult(png(), self.name, "m", req.seed, req.width, req.height)


def svc(*providers, online=True, ask=None):
    return ImageService(list(providers), [p.name for p in providers], is_online=lambda: online, ask=ask)


async def test_falls_back_in_order_and_records_attempts():
    a, b, c = FakeProvider("local", True, fail="oom"), FakeProvider("pollinations", ok=False), FakeProvider("hf")
    r = await svc(a, b, c).generate(GenRequest("a cat"))
    assert r.provider == "hf" and r.seed > 0 and a.calls and not b.calls
    assert r.extra["attempts"][0] == "this laptop oom happened" and "no key" in r.extra["attempts"][1]


async def test_offline_mode_never_uses_cloud_in_auto():
    local, cloud = FakeProvider("local", True, fail="crashed"), FakeProvider("pollinations")
    with pytest.raises(ProviderError) as e:
        await svc(local, cloud, online=False).generate(GenRequest("a cat"))
    assert not cloud.calls and "offline" in str(e.value) and "online mode" in str(e.value)
    r = await svc(local, cloud, online=False).generate(GenRequest("a cat"), provider="cloud")  # explicit = consent
    assert r.provider == "pollinations"


async def test_cancel_and_blocked_do_not_fall_back():
    a, b = FakeProvider("local", True, fail="cancelled"), FakeProvider("cloud")
    with pytest.raises(ProviderError):
        await svc(a, b).generate(GenRequest("a cat"))
    assert not b.calls
    with pytest.raises(ContentBlocked):
        await svc(a, b).generate(GenRequest("naked kids"))
    assert len(a.calls) == 1


async def test_seed_is_kept_when_given():
    p = FakeProvider("local", True)
    r = await svc(p).generate(GenRequest("x", seed=1234))
    assert r.seed == 1234


# ---- cloud providers (mock HTTP) --------------------------------------------------------
def mock_client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_pollinations_request_and_errors(monkeypatch):
    seen = {}

    def ok(req: httpx.Request):
        seen["url"], seen["auth"] = str(req.url), req.headers.get("authorization")
        return httpx.Response(200, content=png(fmt="JPEG"), headers={"content-type": "image/jpeg"})

    monkeypatch.setenv("POLLINATIONS_API_KEY", "sk_test")
    p = PollinationsProvider(PollinationsCfg(), mock_client(ok))
    async def prog(f, s): pass
    r = await p.generate(GenRequest("a red fox, snow", width=1000, height=500, seed=42), prog)
    assert seen["url"].startswith("https://gen.pollinations.ai/image/a%20red%20fox%2C%20snow?")
    assert "model=zimage" in seen["url"] and "width=992" in seen["url"] and "seed=42" in seen["url"]
    assert seen["auth"] == "Bearer sk_test" and r.mime == "image/jpeg" and r.provider == "pollinations"

    for status, kind in ((401, "rejected"), (402, "rate_limited"), (429, "rate_limited"), (500, "server")):
        p = PollinationsProvider(PollinationsCfg(), mock_client(lambda req, s=status: httpx.Response(
            s, json={"success": False, "error": {"message": "nope", "code": "X"}})))
        with pytest.raises(ProviderError) as e:
            await p.generate(GenRequest("x"), prog)
        assert e.value.kind == kind and e.value.should_fallback

    monkeypatch.delenv("POLLINATIONS_API_KEY")
    assert PollinationsProvider(PollinationsCfg()).configured()[0] is False


async def test_huggingface_request(monkeypatch):
    seen = {}

    def ok(req: httpx.Request):
        seen["url"], seen["body"] = str(req.url), json.loads(req.content)
        return httpx.Response(200, content=png(), headers={"content-type": "image/png"})

    monkeypatch.setenv("HF_TOKEN", "hf_x")
    p = HuggingFaceProvider(HFProviderCfg(), mock_client(ok))
    async def prog(f, s): pass
    r = await p.generate(GenRequest("a fox", negative_prompt="blurry", width=512, height=768, seed=3), prog)
    assert seen["url"].endswith("/hf-inference/models/black-forest-labs/FLUX.1-schnell")
    assert seen["body"] == {"inputs": "a fox", "parameters": {"width": 512, "height": 768, "seed": 3}}
    assert r.provider == "huggingface"
    p = HuggingFaceProvider(HFProviderCfg(), mock_client(lambda r: httpx.Response(503, json={"error": "loading"})))
    with pytest.raises(ProviderError) as e:
        await p.generate(GenRequest("x"), prog)
    assert e.value.kind == "unavailable"


# ---- job queue end-to-end -----------------------------------------------------------------
@pytest.fixture
async def max_app(cfg):
    from core.app import Max

    a = Max(cfg, with_voice=False)
    a.schedule_brain_warmup = lambda: None
    events = []

    async def bc(msg):
        events.append(msg)
    a.hub.broadcast = bc
    a.announced = []

    async def announce(dev, text):
        a.announced.append(text)
    a.announce = announce
    a.events = events
    yield a
    await a.ollama.close()
    a.store.close()


async def run_job(app, job):
    app.jobs.start()
    # q.join() returns after the worker's task_done(), i.e. after the result was emitted AND announced.
    # (Polling job.status raced the announcement under CPU load.)
    try:
        await asyncio.wait_for(app.jobs.q.join(), timeout=20)
    except asyncio.TimeoutError:
        pass  # the test's own assertions report what went wrong
    await app.jobs.stop()
    return job


async def test_batch_job_saves_images_and_metadata(max_app):
    fake = FakeProvider("local", True)
    max_app.images = svc(fake)
    job = await max_app.jobs.submit("a lighthouse at dusk", device="phone", preset="quality", aspect="16:9",
                                    seed=100, count=3, negative="ugly")
    await run_job(max_app, job)
    assert job.status == "done", job.error
    assert job.seeds == [100, 101, 102] and len(job.files) == 3
    assert fake.calls[0].width > fake.calls[0].height and fake.calls[0].preset == "quality"
    meta = json.loads((max_app.jobs.images_dir / job.files[0]).with_suffix(".json").read_text())
    assert meta["seed"] == 100 and meta["provider"] == "local" and meta["negative"] == "ugly"
    assert meta["preset"] == "quality" and meta["prompt"] == "a lighthouse at dusk"
    gal = max_app.jobs.list_images()
    assert len(gal) == 3 and gal[0]["provider"] == "local"
    assert any(e["job"]["progress"] > 0 for e in max_app.events if e["type"] == "job")


async def test_cloud_result_is_announced_and_stored_as_png(max_app):
    class Jpeg(FakeProvider):
        async def generate(self, req, progress):
            return GenResult(png(fmt="JPEG"), self.name, "zimage", req.seed, 64, 64, mime="image/jpeg")
    max_app.images = svc(FakeProvider("local", True, fail="unavailable"), Jpeg("pollinations"))
    job = await run_job(max_app, await max_app.jobs.submit("a cat", device="phone"))
    assert job.provider == "pollinations"
    assert (max_app.jobs.images_dir / job.file).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert "pollinations" in max_app.announced[-1]


async def test_failure_message_reaches_user(max_app):
    max_app.images = svc(FakeProvider("local", True, fail="oom"), online=False)
    job = await run_job(max_app, await max_app.jobs.submit("a cat", device="phone"))
    assert job.status == "error" and "oom" in job.error and "oom" in max_app.announced[-1]


async def test_blocked_prompt_fails_cleanly(max_app):
    fake = FakeProvider("local", True)
    max_app.images = svc(fake)
    job = await run_job(max_app, await max_app.jobs.submit("nude teen", device="phone"))
    assert job.status == "error" and "minors" in job.error and not fake.calls


async def test_cancel_running_job(max_app):
    class Slow(FakeProvider):
        async def generate(self, req, progress):
            await asyncio.sleep(10)
    max_app.images = svc(Slow("local", True))
    max_app.jobs.start()
    job = await max_app.jobs.submit("a cat", device="phone")
    for _ in range(50):
        if job.status == "running":
            break
        await asyncio.sleep(0.02)
    assert max_app.jobs.cancel(job.id)
    for _ in range(50):
        if job.status == "cancelled":
            break
        await asyncio.sleep(0.02)
    await max_app.jobs.stop()
    assert job.status == "cancelled" and max_app.comfy.busy == 0


async def test_variation_reuses_prompt_with_new_seed(max_app):
    fake = FakeProvider("local", True)
    max_app.images = svc(fake)
    job = await run_job(max_app, await max_app.jobs.submit("a red barn", device="phone", seed=5, preset="photoreal"))
    src = max_app.jobs.images_dir / job.file
    var = await run_job(max_app, await max_app.jobs.submit("", device="phone", kind="variation", source=src))
    assert var.status == "done", var.error
    assert fake.calls[-1].prompt == "a red barn" and fake.calls[-1].seed != 5 and var.preset == "photoreal"


# ---- Phase 2: model tiers, new architectures, downloads ---------------------------------------
NEW_ARCH_VARS = {**VARS, "unet_gguf": "m.gguf", "unet_st": "", "clip_gguf": "", "clip_st": "te.safetensors",
                 "clip_type": "lumina2", "vae": "ae.safetensors", "shift": 3.0, "guidance": 4.0}


@pytest.mark.parametrize("name", ["zimage", "flux2", "flux2_dev", "qwen_image"])
def test_new_arch_workflows_pick_the_right_loaders(name):
    wf = templates.build(name, NEW_ARCH_VARS)
    types = {n["class_type"] for n in wf.values()}
    assert "UnetLoaderGGUF" in types and "UNETLoader" not in types
    assert "CLIPLoader" in types and "CLIPLoaderGGUF" not in types
    wf = templates.build(name, {**NEW_ARCH_VARS, "unet_gguf": "", "unet_st": "m.safetensors",
                                "clip_gguf": "q.gguf", "clip_st": ""})
    types = {n["class_type"] for n in wf.values()}
    assert "UNETLoader" in types and "UnetLoaderGGUF" not in types and "CLIPLoaderGGUF" in types
    for n in wf.values():
        for v in n["inputs"].values():
            if isinstance(v, list) and len(v) == 2 and isinstance(v[1], int):
                assert v[0] in wf


def test_every_profile_and_model_is_consistent():
    from core.config import load_config
    from core.downloads_images import needed_models, plan

    cfg = load_config()
    for prof in cfg.profiles:
        for key in needed_models(cfg, prof):
            m = cfg.images.models[key]   # KeyError = a profile points at an unknown model
            if not m.is_checkpoint:
                assert m.clip and m.clip_type and m.vae, key
                templates.build(m.workflow or m.arch, {**NEW_ARCH_VARS, "unet_gguf": m.file, "clip_type": m.clip_type})
            files = {rel.split("/")[-1] for rel in m.downloads}
            assert m.file in files, key
            for f in (m.clip, m.vae, m.lora):
                assert not f or f in files, (key, f)
        if prof.image_edit:
            assert cfg.images.models[prof.image_edit].is_checkpoint
        items, problems = plan(cfg, prof)
        assert not problems and all(u.startswith("https://") for _, u, _ in items)
        assert len({d for _, _, d in items}) == len(items)  # shared text encoders only once


def test_local_provider_routes_archs_and_reports_missing(tmp_path):
    from core.config import ImageModel, ImagesCfg, Profile
    from gen.comfy import Comfy
    from gen.providers.local import LocalComfyProvider

    root = tmp_path / "comfy"
    for rel in ("diffusion_models/k.gguf", "text_encoders/q.gguf", "vae/v.safetensors", "checkpoints/ds.safetensors"):
        (root / "models" / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / "models" / rel).write_bytes(b"x")
    cfg = ImagesCfg(models={
        "klein": ImageModel(file="k.gguf", arch="flux2", clip="q.gguf", clip_type="flux2", vae="v.safetensors",
                            steps=4, sampler="euler", native=768),
        "ds": ImageModel(file="ds.safetensors", steps=6, sampler="lcm"),
        "zi": ImageModel(file="zz.gguf", arch="zimage", clip="q.gguf", clip_type="lumina2", vae="v.safetensors")})
    prof = Profile(name="t", image="ds", image_presets={"fast": "klein", "photoreal": "zi"}, image_edit="ds")
    p = LocalComfyProvider(Comfy("http://x", root, [], tmp_path, 3), cfg, prof, root)
    with pytest.raises(ProviderError, match="ComfyUI-GGUF"):
        p.build_workflow(GenRequest("a fox", width=700, height=500, preset="fast"))
    (root / "custom_nodes" / "ComfyUI-GGUF").mkdir(parents=True)
    wf, key, m, steps = p.build_workflow(GenRequest("a fox", width=700, height=500, preset="fast"))
    assert key == "klein" and steps == 4
    assert wf["7"]["class_type"] == "EmptyFlux2LatentImage" and wf["7"]["inputs"]["width"] % 16 == 0
    with pytest.raises(ProviderError) as e:
        p.build_workflow(GenRequest("a fox", preset="photoreal"))
    assert e.value.kind == "not_configured" and "zz.gguf" in e.value.message and "--model zi" in e.value.message
    wf, key, *_ = p.build_workflow(GenRequest("x", preset="fast", source_image="s.png", denoise=0.5), "s.png")
    assert key == "ds" and wf["4"]["class_type"] == "LoadImage"   # edits use the checkpoint model


# ---- Phase 3: prompt enhancer -------------------------------------------------------------------
async def test_enhancer_parses_json_and_variants():
    from gen import enhance

    async def js(q):
        assert "red fox" in q and "60 words" in q
        return '<think>hmm</think>\n```json\n{"prompt": "a red fox in fresh snow, golden hour, 85mm lens, shallow depth of field", "negative": "blurry, extra legs"}\n```'
    out = await enhance.enhance(js, "red fox", "photoreal")
    assert out["prompt"].startswith("a red fox") and out["negative"] == "blurry, extra legs" and out["original"] == "red fox"

    async def plain(q):
        return "Prompt: a lighthouse on a cliff at dusk, crashing waves, moody sky\n\nNegative: blur"
    assert (await enhance.enhance(plain, "lighthouse"))["prompt"].startswith("a lighthouse")

    async def junk(q):
        return "ok"
    assert await enhance.enhance(junk, "x") is None

    async def down(q):
        raise ConnectionError("ollama down")
    assert await enhance.enhance(down, "x") is None

    async def long(q):
        assert "110 words" in q
        return '{"prompt": "' + " ".join(["word"] * 400) + '"}'
    assert len((await enhance.enhance(long, "x", long_encoder=True))["prompt"].split()) <= 143


async def test_job_uses_enhanced_prompt_and_rechecks_it(max_app):
    fake = FakeProvider("local", True)
    max_app.images = svc(fake)

    async def enh(prompt, preset):
        return {"prompt": f"{prompt}, cinematic lighting, 35mm photo", "negative": "blurry", "original": prompt}
    max_app.enhance_prompt = enh
    job = await run_job(max_app, await max_app.jobs.submit("a cat", device="phone", enhance=True))
    assert job.status == "done" and fake.calls[0].prompt == "a cat, cinematic lighting, 35mm photo"
    assert job.final_prompt == fake.calls[0].prompt and fake.calls[0].negative_prompt == "blurry"
    meta = json.loads((max_app.jobs.images_dir / job.file).with_suffix(".json").read_text())
    assert meta["prompt"] == "a cat" and meta["enhanced"] is True

    async def sneaky(prompt, preset):
        return {"prompt": "nude teen girl", "negative": "", "original": prompt}
    max_app.enhance_prompt = sneaky
    job = await run_job(max_app, await max_app.jobs.submit("a girl", device="phone", enhance=True))
    assert job.status == "error" and "minors" in job.error and len(fake.calls) == 1


# ---- Phase 4: HTTP API ------------------------------------------------------------------------
def test_image_http_api(cfg, monkeypatch):
    import time as _t

    from fastapi.testclient import TestClient

    from core.app import Max
    from core.server import create_app

    app = Max(cfg, with_voice=False)

    async def no_warm(*a, **k):
        return None
    monkeypatch.setattr(app.ollama, "warm", no_warm)
    app.schedule_brain_warmup = lambda: None
    fake = FakeProvider("local", True)
    app.images = svc(fake, FakeProvider("pollinations", ok=False), online=False)
    tok = app.devices.add("ipad")
    h = {"Authorization": f"Bearer {tok}"}
    with TestClient(create_app(app)) as c:
        assert c.get("/api/images/options").status_code == 401           # token required
        o = c.get("/api/images/options", headers=h).json()
        assert o["presets"] == ["fast", "quality", "photoreal"] and o["providers"][1]["configured"] is False
        r = c.post("/api/images/generate", headers=h, json={"prompt": "naked kids"})
        assert r.status_code == 400 and "minors" in r.json()["detail"] and not fake.calls
        r = c.post("/api/images/generate", headers=h, json={"prompt": "a koi pond", "preset": "photoreal",
                                                            "aspect": "9:16", "count": 2, "seed": 77})
        assert r.status_code == 200 and r.json()["count"] == 2 and r.json()["device"] == "ipad"
        jid = r.json()["id"]
        for _ in range(100):
            j = next(x for x in c.get("/api/jobs", headers=h).json() if x["id"] == jid)
            if j["status"] == "done":
                break
            _t.sleep(0.02)
        assert j["status"] == "done" and j["seeds"] == [77, 78] and len(j["urls"]) == 2
        assert fake.calls[0].height > fake.calls[0].width
        name = j["files"][0]
        assert c.get(j["urls"][0], headers=h).status_code == 200
        r = c.post(f"/api/images/{name}/variation", headers=h, json={})
        assert r.status_code == 200 and r.json()["kind"] == "variation"
        assert c.post("/api/images/nope.png/upscale", headers=h).status_code == 404
        assert c.post("/api/jobs/zzz/cancel", headers=h).json() == {"ok": False}
        gal = c.get("/api/gallery", headers=h).json()
        assert gal[0]["provider"] == "local"
    app.store.close()


async def test_unexpected_provider_exception_still_falls_back():
    class Buggy(FakeProvider):
        async def generate(self, req, progress):
            raise KeyError("boom")
    r = await svc(Buggy("local", True), FakeProvider("pollinations")).generate(GenRequest("a cat"))
    assert r.provider == "pollinations" and "KeyError" in r.extra["attempts"][0]
