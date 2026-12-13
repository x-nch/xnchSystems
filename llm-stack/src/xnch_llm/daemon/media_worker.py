import asyncio
import gc
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from ..config import ModelSpec


class MediaWorker(Protocol):
    def loaded(self) -> set[str]: ...

    async def load(self, name: str, spec: ModelSpec) -> None: ...

    async def unload(self, name: str) -> None: ...

    async def generate_image(self, prompt: str, steps: int) -> Path: ...

    async def generate_video(self, prompt: str, steps: int) -> Path: ...


class StubMediaWorker:
    """Placeholder worker: media generation is not installed."""

    def loaded(self) -> set[str]:
        return set()

    async def load(self, name: str, spec: ModelSpec) -> None:
        raise NotImplementedError("media worker not installed")

    async def unload(self, name: str) -> None:
        return None

    async def generate_image(self, prompt: str, steps: int) -> Path:
        raise NotImplementedError("media worker not installed")

    async def generate_video(self, prompt: str, steps: int) -> Path:
        raise NotImplementedError("media worker not installed")


def _default_pipeline_factory(spec: ModelSpec) -> Any:
    """Load a diffusers pipeline with NF4 quantization (runs on the 3090 only)."""
    import torch
    from diffusers import DiffusionPipeline
    from transformers import BitsAndBytesConfig

    quantization_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_compute_dtype=torch.float16,
        bnb_4bit_quant_type="nf4",
    )
    pipe = DiffusionPipeline.from_pretrained(
        spec.hf_id,
        torch_dtype=torch.float16,
        quantization_config=quantization_config,
        low_cpu_mem_usage=True,
    )
    pipe.enable_model_cpu_offload()
    return pipe


def _release_gpu() -> None:
    gc.collect()
    try:
        import torch

        torch.cuda.empty_cache()
    except ImportError:
        pass


class DiffusersMediaWorker:
    """Owns at most one diffusers pipeline at a time (max_concurrent_gen = 1)."""

    def __init__(
        self,
        output_dir: Path,
        pipeline_factory: Callable[[ModelSpec], Any] | None = None,
    ) -> None:
        self._output_dir = output_dir
        self._output_dir.mkdir(parents=True, exist_ok=True)
        self._factory = pipeline_factory or _default_pipeline_factory
        self._pipe: Any | None = None
        self._loaded_name: str | None = None
        self._lock = asyncio.Lock()

    def loaded(self) -> set[str]:
        return {self._loaded_name} if self._loaded_name else set()

    async def load(self, name: str, spec: ModelSpec) -> None:
        async with self._lock:
            if self._loaded_name == name:
                return
            if self._loaded_name is not None:
                self._pipe = None
                self._loaded_name = None
                _release_gpu()
            self._pipe = self._factory(spec)
            self._loaded_name = name

    async def unload(self, name: str) -> None:
        async with self._lock:
            if self._loaded_name != name:
                return
            self._pipe = None
            self._loaded_name = None
            _release_gpu()

    async def generate_image(self, prompt: str, steps: int) -> Path:
        if self._pipe is None:
            raise RuntimeError("no media model loaded")
        result = self._pipe(prompt=prompt, num_inference_steps=steps)
        image = result.images[0]
        path = self._output_dir / f"image-{int(time.time())}.png"
        image.save(path)
        return path

    async def generate_video(self, prompt: str, steps: int) -> Path:
        if self._pipe is None:
            raise RuntimeError("no media model loaded")
        result = self._pipe(prompt=prompt, num_inference_steps=steps)
        frames = result.frames[0]
        path = self._output_dir / f"video-{int(time.time())}.mp4"
        _save_video(frames, path)
        return path


def _save_video(frames: Any, path: Path) -> None:
    from diffusers.utils import export_to_video

    export_to_video(frames, str(path))


class FakeMediaWorker:
    """Test double recording every call."""

    def __init__(self, image_path: Path | None = None, video_path: Path | None = None) -> None:
        self.calls: list[tuple[str, str]] = []
        self._loaded: set[str] = set()
        self._image_path = image_path or Path("/tmp/fake.png")
        self._video_path = video_path or Path("/tmp/fake.mp4")

    def loaded(self) -> set[str]:
        return set(self._loaded)

    async def load(self, name: str, spec: ModelSpec) -> None:
        self.calls.append(("load", name))
        self._loaded.add(name)

    async def unload(self, name: str) -> None:
        self.calls.append(("unload", name))
        self._loaded.discard(name)

    async def generate_image(self, prompt: str, steps: int) -> Path:
        self.calls.append(("image", prompt))
        return self._image_path

    async def generate_video(self, prompt: str, steps: int) -> Path:
        self.calls.append(("video", prompt))
        return self._video_path


def make_media_worker(data_dir: Path) -> MediaWorker:
    """Pick the diffusers worker only when torch/diffusers are installed (GPU box)."""
    import importlib.util

    if importlib.util.find_spec("torch") and importlib.util.find_spec("diffusers"):
        return DiffusersMediaWorker(data_dir / "media")
    return StubMediaWorker()
