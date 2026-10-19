"""Configuration: config.yaml (settings) + .env (secrets)."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Paths(BaseModel):
    data: str = "D:/MAX"
    comfyui: str = "D:/MAX/ComfyUI"
    scripts: str = "./scripts"


class Server(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8765


class STTChoice(BaseModel):
    model: str = "small"
    device: str = "cpu"
    compute_type: str = "int8"
    cpu_fallback: str | None = None   # lighter model if the GPU path is unavailable


class Profile(BaseModel):
    name: str
    min_vram_gb: float = 0
    llm: str = "qwen3:4b-instruct"
    llm_ctx: int = 8192
    llm_num_gpu: int | None = None   # None = let Ollama decide the CPU/GPU split
    vision: str = "qwen3-vl:4b-instruct"
    vision_on_cpu: bool = False   # run the vision model on CPU so the brain never leaves the GPU
    stt: STTChoice = Field(default_factory=STTChoice)
    image: str = "sdxl-turbo"
    image_size: int = 512
    image_presets: dict[str, str] = Field(default_factory=dict)  # preset -> model key, overrides images.presets
    image_edit: str = ""        # SD1.5/SDXL checkpoint used for edits + HD ("" = first checkpoint among presets)


class LLMCfg(BaseModel):
    ollama_url: str = "http://127.0.0.1:11434"
    fallback_model: str = "qwen3:1.7b"
    embed_model: str = "nomic-embed-text"
    keep_alive: str = "30m"
    temperature: float = 0.6
    max_tool_rounds: int = 6
    request_timeout_s: float = 180


class Provider(BaseModel):
    name: str
    base_url: str
    key_env: str
    model: str
    extra: dict[str, Any] = Field(default_factory=dict)

    @property
    def api_key(self) -> str | None:
        return os.environ.get(self.key_env) or None


class OnlineCfg(BaseModel):
    policy: str = "smart"
    providers: list[Provider] = Field(default_factory=list)


class VoiceCfg(BaseModel):
    local_mic: bool = True
    input_device: str | int | None = None
    output_device: str | int | None = None
    wake_phrases: list[str] = Field(default_factory=lambda: ["hey max"])
    wake_model: str = "tiny"
    openwakeword_model: str | None = None
    language: str | None = "en"
    vad_threshold: float = 0.5
    end_silence_ms: int = 700
    max_utterance_s: float = 20
    follow_up_s: float = 6
    barge_in_local: str = "wake"
    barge_in_remote: str = "vad"
    tts_voice: str = "am_michael"
    tts_speed: float = 1.05
    tts_model: str = "kokoro-v1.0.int8.onnx"


CHECKPOINT_ARCHS = ("sd15", "sdxl")


class ImageModel(BaseModel):
    file: str                  # checkpoint (sd15/sdxl) or diffusion model (.safetensors or .gguf)
    arch: str = "sd15"         # sd15 | sdxl | zimage | flux2 | flux2_dev | qwen_image
    workflow: str = ""         # template override ("" = preset workflow for checkpoints, arch for the rest)
    clip: str = ""             # text encoder file (models/text_encoders) for non-checkpoint archs
    clip_type: str = ""        # CLIPLoader type: lumina2 (Z-Image), flux2, qwen_image
    vae: str = ""              # separate VAE file (models/vae); optional for checkpoints
    shift: float = 3.0         # ModelSamplingAuraFlow shift (Z-Image, Qwen-Image)
    guidance: float = 4.0      # FluxGuidance (FLUX.2 dev)
    size_gb: float = 0         # total download size, for messages
    license: str = ""
    downloads: dict[str, str] = Field(default_factory=dict)  # "<models subfolder>/<file>": url
    cfg: float = 1.0
    sampler: str = "euler_ancestral"
    scheduler: str = "sgm_uniform"
    steps: int | None = None   # overrides images.steps for this model
    native: int | None = None  # training resolution (512 SD1.5, 1024 SDXL); None = profile image_size
    lora: str = ""             # optional LoRA file in ComfyUI/models/loras (e.g. a few-step "Hyper"/"LCM" LoRA)
    lora_strength: float = 1.0
    clip_skip: int = -1        # photoreal workflow: -1 = none, -2 = skip last CLIP layer
    negative: str | None = None  # model-specific default negative prompt

    @property
    def is_checkpoint(self) -> bool:
        return self.arch in CHECKPOINT_ARCHS

    @property
    def needs_gguf(self) -> bool:
        return self.file.endswith(".gguf") or self.clip.endswith(".gguf")


class ImagePreset(BaseModel):
    workflow: str = "fast"     # template name in /workflows
    model: str = ""            # key in images.models ("" = profile.image)
    steps: int | None = None   # overrides the model's steps
    cfg: float | None = None
    hires_scale: float = 1.5   # quality workflow
    hires_steps: int | None = None
    hires_denoise: float = 0.45


class LocalProviderCfg(BaseModel):
    start_timeout_s: float = 240     # ComfyUI boot + first model load (a cold start on a GTX 1650 is ~2 min)
    generate_timeout_s: float = 300  # one image; slower than this -> next provider


class PollinationsCfg(BaseModel):
    base_url: str = "https://gen.pollinations.ai"
    key_env: str = "POLLINATIONS_API_KEY"
    model: str = "zimage"            # alias of tongyi-mai/z-image-turbo (free tier). List: GET /image/models
    timeout_s: float = 120

    @property
    def api_key(self) -> str | None:
        return os.environ.get(self.key_env) or None


class HFProviderCfg(BaseModel):
    base_url: str = "https://router.huggingface.co/hf-inference/models"
    key_env: str = "HF_TOKEN"
    model: str = "black-forest-labs/FLUX.1-schnell"
    timeout_s: float = 120

    @property
    def api_key(self) -> str | None:
        return os.environ.get(self.key_env) or None


def _default_presets() -> dict[str, ImagePreset]:
    return {"fast": ImagePreset(workflow="fast"),
            "quality": ImagePreset(workflow="quality"),
            "photoreal": ImagePreset(workflow="photoreal")}


class ImagesCfg(BaseModel):
    comfy_url: str = "http://127.0.0.1:8188"
    comfy_args: list[str] = Field(default_factory=lambda: ["--lowvram", "--disable-auto-launch"])
    idle_shutdown_min: float = 3
    steps: int = 4
    open_on_laptop: bool = True
    models: dict[str, ImageModel] = Field(default_factory=dict)
    presets: dict[str, ImagePreset] = Field(default_factory=_default_presets)
    # Provider order for "Auto". Names: local, pollinations, huggingface.
    providers: list[str] = Field(default_factory=lambda: ["local", "pollinations", "huggingface"])
    cloud_requires_online: bool = True   # Auto never sends a prompt off the laptop in OFFLINE mode
    default_negative: str = "blurry, low quality, deformed, watermark, text artifacts"
    upscale_model: str = ""              # file in ComfyUI/models/upscale_models for the HD button ("" = Lanczos)
    upscale_url: str = ""                # where `max download` gets upscale_model from
    upscale_denoise: float = 0.3
    enhance_default: bool = False        # prompt enhancer on by default
    max_batch: int = 4
    # Keep the image model in VRAM after the queue empties? None = auto: only on GPUs >= 12 GB.
    # On smaller GPUs the model is moved to RAM so the LLM can use the GPU (next image reloads in seconds).
    keep_in_vram: bool | None = None
    # ComfyUI process: "keep" = start with MAX and keep running (model cached in RAM, no cold starts),
    # "ondemand" = start on the first image, stop after idle_shutdown_min, "auto" = keep on GPUs >= 6 GB.
    engine: str = "auto"
    local: LocalProviderCfg = Field(default_factory=LocalProviderCfg)
    pollinations: PollinationsCfg = Field(default_factory=PollinationsCfg)
    huggingface: HFProviderCfg = Field(default_factory=HFProviderCfg)


class MemoryCfg(BaseModel):
    recent_messages: int = 12
    summarize_after: int = 24
    recall_k: int = 4
    recall_min_score: float = 0.55
    voice_conversation_idle_h: float = 2
    backup_keep: int = 14


class ToolsCfg(BaseModel):
    confirm_timeout_s: float = 45
    search_roots: list[str] = Field(default_factory=lambda: ["~/Desktop", "~/Documents", "~/Downloads"])
    find_time_budget_s: float = 6


class Config(BaseModel):
    paths: Paths = Field(default_factory=Paths)
    server: Server = Field(default_factory=Server)
    profile: str = "auto"
    profiles: list[Profile] = Field(default_factory=list)
    llm: LLMCfg = Field(default_factory=LLMCfg)
    online: OnlineCfg = Field(default_factory=OnlineCfg)
    voice: VoiceCfg = Field(default_factory=VoiceCfg)
    images: ImagesCfg = Field(default_factory=ImagesCfg)
    memory: MemoryCfg = Field(default_factory=MemoryCfg)
    tools: ToolsCfg = Field(default_factory=ToolsCfg)

    # ---- derived paths -------------------------------------------------
    @property
    def data_dir(self) -> Path:
        return Path(os.path.expanduser(self.paths.data))

    @property
    def models_dir(self) -> Path:
        return self.data_dir / "models"

    @property
    def media_dir(self) -> Path:
        return self.data_dir / "media"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "data" / "max.db"

    @property
    def scripts_dir(self) -> Path:
        p = Path(os.path.expanduser(self.paths.scripts))
        return p if p.is_absolute() else (PROJECT_ROOT / p).resolve()

    @property
    def comfy_dir(self) -> Path:
        return Path(os.path.expanduser(self.paths.comfyui))

    @property
    def cuda_lib_dirs(self) -> list[Path]:
        """Places that may hold cuBLAS/cuDNN DLLs (ComfyUI's PyTorch ships them)."""
        return [self.comfy_dir / ".venv" / "Lib" / "site-packages" / "torch" / "lib"]

    def ensure_dirs(self) -> None:
        for d in (
            self.data_dir / "data",
            self.models_dir,
            self.media_dir / "images",
            self.media_dir / "screenshots",
            self.media_dir / "uploads",
            self.data_dir / "notes",
            self.data_dir / "backups",
            self.logs_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)

    def active_profile(self) -> Profile:
        from core.hardware import select_profile, probe

        if not self.profiles:
            return Profile(name="default")
        if self.profile != "auto":
            for p in self.profiles:
                if p.name == self.profile:
                    return p
        return select_profile(self.profiles, probe())


def load_config(path: Path | None = None) -> Config:
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    path = path or Path(os.environ.get("MAX_CONFIG", PROJECT_ROOT / "config.yaml"))
    raw: dict[str, Any] = {}
    if path.exists():
        with open(path, encoding="utf-8-sig") as f:  # tolerate a BOM added by Windows editors
            raw = yaml.safe_load(f) or {}
    return Config.model_validate(raw)


@lru_cache(maxsize=1)
def get_config() -> Config:
    return load_config()
