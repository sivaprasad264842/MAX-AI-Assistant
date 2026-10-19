from PIL import Image

from gen import workflows
from gen.jobs import _fit


def test_fit_keeps_pixel_budget():
    assert _fit(1920, 1080, 512) == (640, 384)
    assert _fit(None, None, 512) == (512, 512)
    assert _fit(1024, 1024, 768) == (768, 768)
    w, h = _fit(10000, 100, 512)
    assert w <= 768 and h >= 256 and w % 64 == 0 and h % 64 == 0


def test_workflows_are_wired():
    wf = workflows.txt2img("m.safetensors", "a fox", width=640, height=384, steps=6, cfg=1.5, sampler="lcm")
    assert wf["4"]["inputs"]["width"] == 640 and wf["5"]["inputs"]["steps"] == 6
    for node in wf.values():  # every link points at an existing node
        for v in node["inputs"].values():
            if isinstance(v, list):
                assert v[0] in wf
    ed = workflows.img2img("m.safetensors", "src.png", "night", denoise=0.25, steps=4)
    assert ed["5"]["inputs"]["denoise"] == 0.25 and ed["5"]["inputs"]["steps"] >= 8  # steps * denoise >= 2


def test_prepare_source(tmp_path):
    src = tmp_path / "big.jpg"
    Image.new("RGB", (1500, 1000), "red").save(src)
    out = workflows.prepare_source(src, tmp_path / "s.png", 512)
    with Image.open(out) as im:
        assert im.size == (512, 320)
