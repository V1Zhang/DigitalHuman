"""Generate an age-edited reference portrait with a local FLUX.2 model."""

import gc
import secrets
from pathlib import Path
from threading import Lock

from PIL import Image


WIDTH = 704
HEIGHT = 1024
BACKGROUNDS = (
    "a quiet bookshop",
    "a shady courtyard",
    "a bright living room",
    "a cafe by a window",
    "a tree-lined park",
    "a covered garden terrace",
)


class FluxUnavailable(RuntimeError):
    """Required local weights or inference runtime are unavailable."""


def _age_prompt(age: int, background: str) -> str:
    return (
        f"A natural phone photo of the same person from the reference at age {age}. "
        "Preserve their recognizable facial identity, eye spacing, and nose shape. "
        "Make the face proportions, skin texture, and hair look natural for their age. "
        f"Change the background to {background}, with soft daylight. "
        "Show one front-facing person from the shoulders up. Keep both eyes and the "
        "entire face and mouth visible, with a relaxed, neutral expression."
    )


def _align_nf4_compute_dtype(pipeline, dtype) -> None:
    try:
        from bitsandbytes.nn import Linear4bit
    except ImportError:
        return

    for component in (pipeline.text_encoder, pipeline.transformer):
        for layer in component.modules():
            if isinstance(layer, Linear4bit):
                layer.compute_dtype = dtype
                layer.compute_type_is_set = True


class FluxPortraitGenerator:
    """Load a local Diffusers checkpoint once and reuse it for portrait requests."""

    def __init__(self, model_path: Path, keep_loaded: bool = True):
        self._model_path = model_path.expanduser().resolve()
        self._keep_loaded = keep_loaded
        self._lock = Lock()
        self._pipeline = None
        self._torch = None

    def _load_pipeline(self) -> None:
        if not (self._model_path / "model_index.json").is_file():
            raise FluxUnavailable("请将 FLUX_MODEL_PATH 指向已下载的 FLUX.2 klein 4B Diffusers 模型目录。")

        try:
            import torch
        except (ImportError, OSError) as exc:
            raise FluxUnavailable("请安装支持 CUDA 的 PyTorch。") from exc
        if not torch.cuda.is_available():
            raise FluxUnavailable("FLUX.2 年龄生成需要可用的 NVIDIA CUDA GPU。")

        try:
            from diffusers import Flux2KleinPipeline

            dtype = torch.bfloat16 if torch.cuda.is_bf16_supported(including_emulation=False) else torch.float16
            pipeline = Flux2KleinPipeline.from_pretrained(
                str(self._model_path),
                torch_dtype=dtype,
                local_files_only=True,
                use_safetensors=True,
            )
            _align_nf4_compute_dtype(pipeline, dtype)
            pipeline.to("cuda:0")
            pipeline.set_progress_bar_config(disable=True)
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            raise FluxUnavailable("FLUX.2 模型加载失败，请检查本地权重、推理依赖与 GPU 显存。") from exc

        self._torch = torch
        self._pipeline = pipeline

    def generate(self, image: Image.Image, age: int) -> Image.Image:
        prompt = _age_prompt(age, secrets.choice(BACKGROUNDS))
        seed = secrets.randbits(63)
        reference = image.convert("RGB")
        reference.thumbnail((HEIGHT, HEIGHT), Image.Resampling.LANCZOS)

        with self._lock:
            try:
                if self._pipeline is None:
                    self._load_pipeline()
                torch = self._torch
                with torch.inference_mode():
                    result = self._pipeline(
                        image=reference,
                        prompt=prompt,
                        width=WIDTH,
                        height=HEIGHT,
                        num_inference_steps=4,
                        guidance_scale=1.0,
                        generator=torch.Generator(device="cuda:0").manual_seed(seed),
                    )
            finally:
                if not self._keep_loaded and self._torch is not None:
                    self._pipeline = None
                    gc.collect()
                    self._torch.cuda.empty_cache()

        portrait = result.images[0].convert("RGB")
        if portrait.size != (WIDTH, HEIGHT) or all(low == high for low, high in portrait.getextrema()):
            raise RuntimeError("FLUX.2 returned an invalid portrait.")
        return portrait
