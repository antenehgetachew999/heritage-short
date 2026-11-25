from __future__ import annotations

import gc
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

from heritage_short.application.ports.workflow_engine import PermanentTaskError
from heritage_short.ports.image_generator import (
    ImageGenerationRequest,
    ImageGenerationResult,
    ImageGeneratorPort,
)


class LocalImageDependencyError(PermanentTaskError):
    """Raised when optional local-image dependencies are not installed."""


class LocalImageModelLoadError(RuntimeError):
    """Raised when the local Stable Diffusion 1.5 model fails to load."""


class LocalImageInferenceError(RuntimeError):
    """Raised when local Stable Diffusion 1.5 inference fails."""


class LocalImageConditioningError(RuntimeError):
    """Raised when Reference-AdaIN conditioning cannot be initialized or applied."""


def _import_sd_dependencies() -> tuple[Any, Any, Any]:
    try:
        import torch
        from diffusers import StableDiffusionPipeline
        from PIL import Image

        return torch, StableDiffusionPipeline, Image
    except ImportError as exc:
        raise LocalImageDependencyError(
            "Missing local image dependencies. Install with: pip install -e '.[local-image]'"
        ) from exc


class _ReferenceAdaINContext(AbstractContextManager["_ReferenceAdaINContext"]):
    """Installs and cleanly removes Reference-AdaIN hooks around a single UNet denoising run."""

    def __init__(
        self,
        *,
        pipeline: Any,
        torch_mod: Any,
        ref_image: Any,
        width: int,
        height: int,
        style_fidelity: float,
        generator: Any,
        device: str,
    ) -> None:
        self.pipeline = pipeline
        self.torch = torch_mod
        self.ref_image = ref_image
        self.width = width
        self.height = height
        self.style_fidelity = float(style_fidelity)
        self.generator = generator
        self.device = device
        self._handles: list[Any] = []
        self._original_unet_forward: Callable[..., Any] | None = None
        self._bank: dict[int, tuple[Any, Any]] = {}
        self._mode: str = "off"

    def __enter__(self) -> _ReferenceAdaINContext:
        unet = getattr(self.pipeline, "unet", None)
        vae = getattr(self.pipeline, "vae", None)
        scheduler = getattr(self.pipeline, "scheduler", None)
        if unet is None or vae is None or scheduler is None:
            raise LocalImageConditioningError(
                "Pipeline is missing vae, unet, or scheduler required for Reference-AdaIN."
            )
        if not hasattr(vae, "encode") or not hasattr(scheduler, "add_noise"):
            raise LocalImageConditioningError(
                "Pipeline VAE/scheduler does not expose encode/add_noise for Reference-AdaIN."
            )
        named_modules = getattr(unet, "named_modules", None)
        if not callable(named_modules):
            raise LocalImageConditioningError("UNet does not expose named_modules().")

        target_blocks = [
            module
            for _, module in named_modules()
            if type(module).__name__ == "BasicTransformerBlock"
            and callable(getattr(module, "register_forward_hook", None))
        ]
        if not target_blocks:
            raise LocalImageConditioningError(
                "No BasicTransformerBlock modules found in UNet for Reference-AdaIN."
            )

        ref_latents = self._encode_reference_latents(vae, unet)
        ref_noise = self._make_reference_noise(ref_latents)
        self._install_hooks(target_blocks, unet, scheduler, ref_latents, ref_noise)
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self._cleanup()

    def _cleanup(self) -> None:
        for handle in self._handles:
            try:
                handle.remove()
            except Exception:
                pass
        self._handles.clear()
        unet = getattr(self.pipeline, "unet", None)
        if unet is not None and self._original_unet_forward is not None:
            unet.forward = self._original_unet_forward
        self._original_unet_forward = None
        self._bank.clear()
        self._mode = "off"

    def _encode_reference_latents(self, vae: Any, unet: Any) -> Any:
        target_dtype = getattr(unet, "dtype", None)
        target_device = getattr(unet, "device", self.device)
        resized = self.ref_image.convert("RGB").resize((self.width, self.height))
        raw_bytes = list(resized.getdata())
        tensor = self.torch.tensor(raw_bytes, dtype=self.torch.float32)
        tensor = tensor.reshape(self.height, self.width, 3).permute(2, 0, 1).unsqueeze(0)
        tensor = (tensor / 127.5) - 1.0
        if target_dtype is not None:
            tensor = tensor.to(device=target_device, dtype=target_dtype)
        else:
            tensor = tensor.to(device=target_device)

        scaling_factor = getattr(getattr(vae, "config", None), "scaling_factor", 0.18215)
        with self.torch.no_grad():
            encoded = vae.encode(tensor)
            latents = encoded.latent_dist.sample(self.generator) * scaling_factor
        return latents

    def _make_reference_noise(self, ref_latents: Any) -> Any:
        if hasattr(self.torch, "randn_like"):
            return self.torch.randn_like(ref_latents)
        return self.torch.zeros_like(ref_latents)

    def _install_hooks(
        self,
        blocks: list[Any],
        unet: Any,
        scheduler: Any,
        ref_latents: Any,
        ref_noise: Any,
    ) -> None:
        self._original_unet_forward = unet.forward

        for idx, block in enumerate(blocks):

            def _make_hook(block_idx: int) -> Callable[[Any, Any, Any], Any]:
                def _hook(_module: Any, _inputs: Any, output: Any) -> Any:
                    if self._mode == "write":
                        mean = output.mean(dim=1, keepdim=True)
                        std = output.std(dim=1, keepdim=True)
                        self._bank[block_idx] = (mean.detach(), std.detach())
                        return output
                    if self._mode == "read" and block_idx in self._bank:
                        ref_mean, ref_std = self._bank[block_idx]
                        cur_mean = output.mean(dim=1, keepdim=True)
                        cur_std = output.std(dim=1, keepdim=True)
                        if ref_mean.shape[0] != output.shape[0]:
                            repeat_factor = output.shape[0] // max(1, ref_mean.shape[0])
                            if repeat_factor > 1:
                                ref_mean = ref_mean.repeat(repeat_factor, 1, 1)
                                ref_std = ref_std.repeat(repeat_factor, 1, 1)
                        normalized = (output - cur_mean) / (cur_std + 1e-6)
                        adain_out = normalized * ref_std + ref_mean
                        fidelity = self.style_fidelity
                        return fidelity * adain_out + (1.0 - fidelity) * output
                    return output

                return _hook

            self._handles.append(block.register_forward_hook(_make_hook(idx)))

        def _wrapped_unet_forward(
            sample: Any,
            timestep: Any,
            encoder_hidden_states: Any,
            *args: Any,
            **kwargs: Any,
        ) -> Any:
            assert self._original_unet_forward is not None
            if self._mode == "write":
                return self._original_unet_forward(
                    sample,
                    timestep,
                    encoder_hidden_states,
                    *args,
                    **kwargs,
                )

            ref_input = scheduler.add_noise(ref_latents, ref_noise, timestep)
            if sample.shape[0] != ref_input.shape[0] and ref_input.shape[0] == 1:
                ref_input = ref_input.repeat(sample.shape[0], 1, 1, 1)
            self._bank.clear()
            self._mode = "write"
            try:
                self._original_unet_forward(
                    ref_input,
                    timestep,
                    encoder_hidden_states,
                    *args,
                    **kwargs,
                )
            finally:
                self._mode = "read"

            try:
                return self._original_unet_forward(
                    sample,
                    timestep,
                    encoder_hidden_states,
                    *args,
                    **kwargs,
                )
            finally:
                self._mode = "off"

        unet.forward = _wrapped_unet_forward


class StableDiffusion15ImageGenerator(ImageGeneratorPort):
    """Local sequential Stable Diffusion 1.5 generator tuned for low-memory execution."""

    def __init__(
        self,
        model_id: str = "stable-diffusion-v1-5/stable-diffusion-v1-5",
        revision: str = "451f4fe16113bff5a5d2269ed5ad43b0592e9a14",
        cache_dir: Path = Path("pipeline-data/model-cache"),
        device_preference: str = "auto",
    ) -> None:
        self.model_id = model_id
        self.revision = revision
        self.cache_dir = cache_dir.resolve()
        self.device_preference = device_preference
        self._pipeline: Any | None = None
        self._torch: Any | None = None
        self._image_cls: Any | None = None
        self._runtime_device = "cpu"

    def generate_image(self, request: ImageGenerationRequest) -> ImageGenerationResult:
        if request.width < 64 or request.height < 64:
            raise PermanentTaskError("Image dimensions must be >= 64x64")
        if request.width % 8 != 0 or request.height % 8 != 0:
            raise PermanentTaskError("Stable Diffusion 1.5 dimensions must be multiples of 8")
        if request.conditioning_mode not in ("none", "reference_adain"):
            raise PermanentTaskError(
                f"Unsupported conditioning_mode '{request.conditioning_mode}'. "
                "Supported modes: none, reference_adain."
            )
        if request.conditioning_fallback not in ("fail", "text_only"):
            raise PermanentTaskError(
                f"Unsupported conditioning_fallback '{request.conditioning_fallback}'. "
                "Supported options: fail, text_only."
            )
        if not 0.0 <= request.reference_style_fidelity <= 1.0:
            raise PermanentTaskError(
                "reference_style_fidelity must be between 0.0 and 1.0."
            )

        selected_ref = self._select_primary_reference(request)
        if request.conditioning_mode == "reference_adain" and selected_ref is not None:
            if not selected_ref.exists() or not selected_ref.is_file():
                raise PermanentTaskError(f"Reference image file is missing: {selected_ref}")

        pipeline = self._ensure_loaded()
        assert self._torch is not None

        prompt = request.prompt.strip()
        generator = None
        if request.seed is not None:
            generator = self._torch.Generator(device="cpu").manual_seed(int(request.seed))

        call_kwargs: dict[str, Any] = {
            "prompt": prompt,
            "negative_prompt": request.negative_prompt,
            "width": request.width,
            "height": request.height,
            "num_inference_steps": request.num_inference_steps,
            "guidance_scale": request.guidance_scale,
            "num_images_per_prompt": 1,
            "generator": generator,
        }

        conditioning_requested = request.conditioning_mode != "none"
        conditioning_applied = False
        fallback_reason: str | None = None
        limitations: list[str] = []
        if len(request.character_reference_images) > 1:
            limitations.append("multi_character_conditioning_unsupported_using_primary_character")

        started = time.monotonic()
        if request.conditioning_mode == "reference_adain" and selected_ref is not None:
            ref_image = self._load_reference_image(selected_ref)
            try:
                with _ReferenceAdaINContext(
                    pipeline=pipeline,
                    torch_mod=self._torch,
                    ref_image=ref_image,
                    width=request.width,
                    height=request.height,
                    style_fidelity=request.reference_style_fidelity,
                    generator=generator,
                    device=self._runtime_device,
                ):
                    image = self._run_pipeline(pipeline, call_kwargs, request.shot_id)
                conditioning_applied = True
                actual_mode = "reference_adain"
            except LocalImageConditioningError as exc:
                if request.conditioning_fallback == "fail":
                    raise LocalImageInferenceError(
                        f"Reference-AdaIN conditioning failed for shot '{request.shot_id}': {exc}"
                    ) from exc
                fallback_reason = str(exc)
                limitations.append("reference_adain_fallback_to_text_only")
                image = self._run_pipeline(pipeline, call_kwargs, request.shot_id)
                actual_mode = "text_prompt_only"
        else:
            image = self._run_pipeline(pipeline, call_kwargs, request.shot_id)
            if conditioning_requested and selected_ref is None:
                fallback_reason = "no_reference_image_available"
                limitations.append("no_reference_image_available")
            elif not conditioning_requested and selected_ref is not None:
                limitations.append("image_conditioning_disabled")
            actual_mode = (
                "text_prompt_only"
                if (selected_ref is not None or request.visual_style or request.character_context)
                else "none"
            )

        request.output_path.parent.mkdir(parents=True, exist_ok=True)
        image.save(request.output_path, format="PNG")

        elapsed_ms = int((time.monotonic() - started) * 1000)
        return ImageGenerationResult(
            shot_id=request.shot_id,
            image_path=request.output_path,
            width=request.width,
            height=request.height,
            seed=request.seed,
            provider="local-sd15",
            model=self.model_id,
            revision=self.revision,
            device=self._runtime_device,
            latency_ms=elapsed_ms,
            parameters={
                "num_inference_steps": request.num_inference_steps,
                "guidance_scale": request.guidance_scale,
                "draft_mode": request.draft_mode,
                "batch_size": 1,
                "reference_style_fidelity": request.reference_style_fidelity,
            },
            cost_basis="local-compute",
            limitations=tuple(dict.fromkeys(limitations)),
            conditioning_requested=conditioning_requested,
            requested_conditioning_mode=request.conditioning_mode,
            conditioning_applied=conditioning_applied,
            conditioning_mode=actual_mode,
            fallback_reason=fallback_reason,
        )

    @staticmethod
    def _select_primary_reference(request: ImageGenerationRequest) -> Path | None:
        if request.character_reference_images:
            return request.character_reference_images[0]
        if request.style_reference_image is not None:
            return request.style_reference_image
        if request.reference_assets:
            return request.reference_assets[0]
        return None

    def _load_reference_image(self, path: Path) -> Any:
        image_cls = self._image_cls
        if image_cls is None or not hasattr(image_cls, "open"):
            raise PermanentTaskError("PIL.Image is required to load reference images.")
        try:
            with image_cls.open(path) as img:
                img.load()
                return img.convert("RGB")
        except Exception as exc:
            raise PermanentTaskError(f"Unable to read reference image '{path}': {exc}") from exc

    @staticmethod
    def _run_pipeline(pipeline: Any, call_kwargs: dict[str, Any], shot_id: str) -> Any:
        try:
            output = pipeline(**call_kwargs)
            images = getattr(output, "images", None)
            if not images:
                raise LocalImageInferenceError("Stable Diffusion pipeline returned no images.")
            return images[0]
        except LocalImageInferenceError:
            raise
        except Exception as exc:
            raise LocalImageInferenceError(
                f"Stable Diffusion 1.5 inference failed for shot '{shot_id}': {exc}"
            ) from exc

    def release(self) -> None:
        torch = self._torch
        self._pipeline = None
        self._image_cls = None
        gc.collect()
        if torch is not None and self._runtime_device == "mps":
            mps_mod = getattr(torch, "mps", None)
            empty_cache = getattr(mps_mod, "empty_cache", None) if mps_mod is not None else None
            if callable(empty_cache):
                try:
                    empty_cache()
                except Exception:
                    pass
        self._torch = None

    def _ensure_loaded(self) -> Any:
        if self._pipeline is not None:
            return self._pipeline

        torch, pipeline_cls, image_cls = _import_sd_dependencies()
        self._torch = torch
        self._image_cls = image_cls
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        preferred_device = self._resolve_device(torch)
        dtype = getattr(torch, "float16", None) if preferred_device in ("mps", "cuda") else getattr(
            torch, "float32", None
        )

        try:
            pipeline = self._load_pipeline(pipeline_cls, dtype=dtype)
        except Exception as exc:
            raise LocalImageModelLoadError(
                f"Unable to load Stable Diffusion model '{self.model_id}' "
                f"(revision={self.revision}): {exc}"
            ) from exc

        try:
            pipeline = pipeline.to(preferred_device)
            self._runtime_device = preferred_device
        except Exception as exc:
            if (
                preferred_device in ("mps", "cuda")
                and self.device_preference.lower().strip() == "auto"
            ):
                try:
                    cpu_dtype = getattr(torch, "float32", None)
                    if cpu_dtype is not None and dtype != cpu_dtype:
                        pipeline = self._load_pipeline(pipeline_cls, dtype=cpu_dtype)
                    pipeline = pipeline.to("cpu")
                    self._runtime_device = "cpu"
                except Exception as fallback_exc:
                    raise LocalImageModelLoadError(
                        f"Unable to place Stable Diffusion model '{self.model_id}' on CPU: "
                        f"{fallback_exc}"
                    ) from fallback_exc
            else:
                raise LocalImageModelLoadError(
                    f"Unable to place Stable Diffusion model '{self.model_id}' "
                    f"on device '{preferred_device}': {exc}"
                ) from exc

        self._configure_memory_saving(pipeline)
        self._pipeline = pipeline
        return self._pipeline

    def _load_pipeline(self, pipeline_cls: Any, *, dtype: Any) -> Any:
        kwargs: dict[str, Any] = {
            "revision": self.revision,
            "cache_dir": str(self.cache_dir),
        }
        if dtype is not None:
            kwargs["torch_dtype"] = dtype
        return pipeline_cls.from_pretrained(self.model_id, **kwargs)

    @staticmethod
    def _configure_memory_saving(pipeline: Any) -> None:
        for method_name in ("enable_attention_slicing", "enable_vae_slicing"):
            method = getattr(pipeline, method_name, None)
            if callable(method):
                method()
        vae = getattr(pipeline, "vae", None)
        vae_slicing = getattr(vae, "enable_slicing", None) if vae is not None else None
        if callable(vae_slicing):
            vae_slicing()
        progress_cfg = getattr(pipeline, "set_progress_bar_config", None)
        if callable(progress_cfg):
            progress_cfg(disable=True)

    def _resolve_device(self, torch: Any) -> str:
        preference = self.device_preference.lower().strip()
        if preference == "cpu":
            return "cpu"
        cuda_available = self._cuda_available(torch)
        mps_available = self._mps_available(torch)
        if preference == "cuda":
            if not cuda_available:
                raise LocalImageModelLoadError(
                    "CUDA device requested for local image generation, but CUDA is unavailable."
                )
            return "cuda"
        if preference == "mps":
            if not mps_available:
                raise LocalImageModelLoadError(
                    "MPS device requested for local image generation, but MPS is unavailable."
                )
            return "mps"
        if preference == "auto":
            if cuda_available:
                return "cuda"
            if mps_available:
                return "mps"
            return "cpu"
        return "cpu"

    @staticmethod
    def _cuda_available(torch: Any) -> bool:
        cuda = getattr(torch, "cuda", None)
        is_available = getattr(cuda, "is_available", None) if cuda is not None else None
        return bool(is_available()) if callable(is_available) else False

    @staticmethod
    def _mps_available(torch: Any) -> bool:
        backends = getattr(torch, "backends", None)
        mps = getattr(backends, "mps", None)
        if mps is None:
            return False
        is_available = getattr(mps, "is_available", None)
        return bool(is_available()) if callable(is_available) else False
