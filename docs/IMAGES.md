# Image generation

MAX makes images through one `ImageService` with three providers, tried in order:

| Provider | Where | Cost | Needs |
|---|---|---|---|
| **local** (primary) | ComfyUI on the laptop's GPU | free, private, unlimited | `setup\install.ps1` + models |
| **pollinations** | gen.pollinations.ai | free tier (pollen credits) | `POLLINATIONS_API_KEY` in `.env` (generation needs a key) |
| **huggingface** | HF Inference Providers | free monthly credits | `HF_TOKEN` in `.env` |

If a provider is down, out of memory, too slow (`images.local.*_timeout_s`), rate-limited or not configured,
the next one is tried, and the app shows which provider made each image. In **OFFLINE** mode "Auto"
never leaves the laptop (`images.cloud_requires_online: true`); picking **Cloud** in the app still works.

Phone and iPad never generate anything themselves: they call the laptop's MAX over Tailscale with their
device token, so the GPU work always happens on the laptop.

## Presets and models per GPU

`max probe` shows the profile picked for your hardware. Each profile maps the three presets to models in
`config.yaml → images.models` (`image_presets`), plus an SD checkpoint for edits and HD (`image_edit`).

| VRAM | Fast | Quality | Photoreal | Download (incl. edit model + upscaler) |
|---|---|---|---|---|
| **4 GB** (GTX 1650) | DreamShaper 8 LCM, 6 steps, 512 px | same + 1.5× hi-res pass | Realistic Vision 6 + Hyper-SD 8-step LoRA | ~4.9 GB |
| 6 GB | FLUX.2 [klein] 4B Q4 GGUF, 4 steps | Z-Image Turbo Q4 GGUF, 8 steps | RealVisXL 5 Lightning (SDXL) | ~20 GB |
| 8 GB | same as 6 GB, at 768 px | | | ~18 GB |
| 12 GB | FLUX.2 [klein] 4B Q8 | Qwen-Image Q3 GGUF + Lightning LoRA | Z-Image Turbo Q8 | ~44 GB |
| 16 GB | FLUX.2 [klein] 4B Q8 | Qwen-Image Q4 GGUF + Lightning LoRA | Z-Image Turbo Q8 | ~47 GB |
| 24 GB+ | FLUX.2 [klein] 4B Q8 | FLUX.2 [dev] Q4 GGUF + Turbo LoRA (needs 64 GB RAM) | Z-Image Turbo Q8 | ~64 GB |

Why these (checked on Hugging Face, 2026-10-19):

- **DreamShaper 8 LCM** (CreativeML OpenRAIL-M): the fastest decent model that fits completely in 4 GB next
  to nothing else; measured ~17 s per 512 px image on a throttled GTX 1650 once loaded.
- **Realistic Vision V6.0 B1** (CreativeML OpenRAIL-M) + **Hyper-SD 1.5 8-step CFG LoRA** (ByteDance; its
  model card states no licence, so it's fine for private use but check before you redistribute images commercially) +
  **sd-vae-ft-mse** (MIT): the most photographic SD1.5 setup that still fits 4 GB, in 8 steps.
- **FLUX.2 [klein] 4B** (Apache-2.0): Black Forest Labs' small distilled FLUX.2, 4 steps. Its Q4 GGUF is
  2.6 GB, so it is the one modern model worth *trying* on 4 GB: `max download --images --model flux2-klein-4b`,
  then set `photoreal: flux2-klein-4b` in the gpu-4gb profile if `max bench-images` is fast enough for you
  (it runs partly from RAM on 4 GB, so expect it to be several times slower than DreamShaper).
- **Z-Image Turbo** (Tongyi-MAI, Apache-2.0): excellent photorealism in 8 steps; 5 GB at Q4.
- **RealVisXL V5.0 Lightning** (OpenRAIL++): photoreal SDXL in ~6 steps; 7 GB, so 6 GB+ only.
- **Qwen-Image** (Apache-2.0, 20B): best prompt following and text in images; 13 GB at Q4.
- **FLUX.2 [dev]** (32B, *FLUX.2 [dev] Non-Commercial License*, fine for private use): top quality, but even
  at Q4 it is 20 GB plus an 18 GB text encoder.
- **Not used:** SDXL and Z-Image on 4 GB (they swap RAM/disk constantly on this laptop class), full-precision
  FLUX.2 [dev] (64 GB of weights, more than any 24 GB card) and **Ideogram 4.0**, which has no downloadable weights.
  It is API-only. Pollinations offers `ideogram-v4-*` and `flux.2-pro` as paid cloud models: set
  `images.pollinations.model` if you buy credits.

## Speed tricks that are on

- Turbo/LCM/Lightning/Hyper few-step models (4–8 steps) everywhere.
- fp16 weights; GGUF quantization for big models; PyTorch SDPA attention (ComfyUI's default; xformers is not needed).
- The model stays cached in RAM between jobs (`--disable-mmap`, classic model management); on ≥12 GB GPUs
  it also stays in VRAM (`images.keep_in_vram`). On smaller GPUs it is moved off the GPU when the queue empties
  so the brain (LLM) can answer quickly; a batch of 4 loads the model once.
- Native-resolution generation (`native:` per model) + tiled VAE decode; the **HD** button does a separate
  2× pass (RealESRGAN x2plus, BSD-3, then a light refine) instead of generating huge images.

## Adding a model or LoRA

1. Put the files in `D:\MAX\ComfyUI\models\` (`checkpoints\` for SD1.5/SDXL, `diffusion_models\` +
   `text_encoders\` + `vae\` for FLUX.2/Z-Image/Qwen-Image, `loras\` for LoRAs). Or add their URLs to
   `downloads:` and run `max download --images --model <key>`.
2. Add an entry under `images.models` in `config.yaml` (copy the closest existing one; `arch` picks the
   workflow, `lora:` adds a LoRA, `native:` sets the resolution).
3. Point a preset at it in your profile: `image_presets: { photoreal: my-model }`.
4. `max doctor` checks the files; `max bench-images` times it.

Workflows live in `/workflows/*.json` (ComfyUI API format). `$name` values are filled in by MAX, nodes with
`"_if"` are dropped when that value is empty. To use your own graph, build it in ComfyUI, *Save (API)*, replace
the values with `$prompt`, `$seed`, `$width`… and set `workflow: <file name>` on the model.

## Content rules

No moderation API, keyword censor or "safe mode" for ordinary adult content. Two hard blocks are built in and
**cannot be configured**: sexual or sexualized content involving minors, and sexual or intimate images of real,
identifiable people (deepfakes). They run on your prompt, on the enhanced prompt, and on edits of uploaded
photos, before any provider is called. Cloud providers apply their own filters on top.
