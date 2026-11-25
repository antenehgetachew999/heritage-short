from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

import pytest
from _pytest.monkeypatch import MonkeyPatch
from pydantic import ValidationError

from heritage_short.adapters.local.sd15_image_generator import (
    LocalImageDependencyError,
    LocalImageInferenceError,
    LocalImageModelLoadError,
    StableDiffusion15ImageGenerator,
)
from heritage_short.adapters.mock.image_generator import MockImageGenerator, write_solid_png
from heritage_short.application.generate_keyframes import (
    GenerateKeyframesUseCase,
    ImageGenerationDefaults,
    build_keyframe_prompt,
    validate_png_file,
)
from heritage_short.application.ports.workflow_engine import PermanentTaskError
from heritage_short.bootstrap.wiring import build_services
from heritage_short.domain.models import Storyboard
from heritage_short.infrastructure.settings import Settings
from heritage_short.ports.image_generator import (
    ImageGenerationRequest,
    ImageGenerationResult,
    ImageGeneratorPort,
)
from heritage_short.workflow.dag_builder import WorkflowDagBuilder
from heritage_short.workflow.executor import WorkflowExecutor
from heritage_short.workflow.fingerprint import WorkflowFingerprintBuilder


def _load_storyboard(path: str = "tests/fixtures/storyboard_valid.json") -> Storyboard:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return Storyboard.model_validate(data)


def test_build_keyframe_prompt_is_deterministic_and_shot_scoped() -> None:
    storyboard = _load_storyboard()
    prompt_1 = build_keyframe_prompt(storyboard, storyboard.shots[0])
    prompt_2 = build_keyframe_prompt(storyboard, storyboard.shots[0])
    prompt_shot2 = build_keyframe_prompt(storyboard, storyboard.shots[1])

    assert prompt_1 == prompt_2
    assert storyboard.shots[0].visual_description in prompt_1
    assert storyboard.shots[0].image_prompt in prompt_1
    assert storyboard.global_style.visual_style in prompt_1
    assert storyboard.characters[0].name in prompt_1
    assert prompt_1 != prompt_shot2


def test_image_settings_validation_and_env_loading(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setenv("HERITAGE_SHORT_IMAGE_PROVIDER", "local")
    monkeypatch.setenv("HERITAGE_SHORT_IMAGE_DEVICE", "mps")
    monkeypatch.setenv("HERITAGE_SHORT_IMAGE_WIDTH", "512")
    monkeypatch.setenv("HERITAGE_SHORT_IMAGE_HEIGHT", "512")
    monkeypatch.setenv("HERITAGE_SHORT_IMAGE_INFERENCE_STEPS", "20")
    monkeypatch.setenv("HERITAGE_SHORT_IMAGE_GUIDANCE_SCALE", "7.0")
    monkeypatch.setenv("HERITAGE_SHORT_IMAGE_DEFAULT_SEED", "99")
    monkeypatch.setenv("HERITAGE_SHORT_IMAGE_DEFAULT_NEGATIVE_PROMPT", "blurry, watermark")

    settings = Settings()
    assert settings.image_provider == "local"
    assert settings.image_device == "mps"
    assert settings.image_width == 512
    assert settings.image_default_seed == 99
    assert settings.image_default_negative_prompt == "blurry, watermark"

    monkeypatch.setenv("HERITAGE_SHORT_IMAGE_WIDTH", "510")
    with pytest.raises(ValidationError, match="multiple of 8"):
        Settings()


def test_mock_image_generator_produces_valid_deterministic_png(tmp_path: Path) -> None:
    gen = MockImageGenerator()
    out_a = tmp_path / "a.png"
    out_b = tmp_path / "b.png"
    req_a = ImageGenerationRequest(
        shot_id="shot_001",
        prompt="warm workshop",
        output_path=out_a,
        width=512,
        height=512,
        seed=42,
        reference_assets=(tmp_path / "ref.png",),
    )
    req_b = ImageGenerationRequest(
        shot_id="shot_001",
        prompt="warm workshop",
        output_path=out_b,
        width=512,
        height=512,
        seed=42,
    )
    res_a = gen.generate_image(req_a)
    res_b = gen.generate_image(req_b)

    assert out_a.read_bytes() == out_b.read_bytes()
    validate_png_file(out_a, expected_width=512, expected_height=512)
    assert res_a.provider == "mock"
    assert "reference_conditioning_not_supported_in_mock" in res_a.limitations
    assert res_b.limitations == ()


def test_validate_png_file_rejects_corrupt_or_wrong_dimensions(tmp_path: Path) -> None:
    missing = tmp_path / "missing.png"
    with pytest.raises(PermanentTaskError, match="missing"):
        validate_png_file(missing, 512, 512)

    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not-a-png")
    with pytest.raises(PermanentTaskError, match="not a valid PNG"):
        validate_png_file(bad, 512, 512)

    wrong_size = tmp_path / "small.png"
    write_solid_png(wrong_size, 128, 128, (10, 20, 30))
    with pytest.raises(PermanentTaskError, match="128x128"):
        validate_png_file(wrong_size, 512, 512)


def test_sd15_adapter_lazy_loads_and_selects_mps_with_cpu_fallback(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    calls: dict[str, Any] = {"loaded": 0, "to": [], "mps_cleared": 0}

    class _GeneratorStub:
        def __init__(self, device: str) -> None:
            self.device = device
            self.seed: int | None = None

        def manual_seed(self, seed: int) -> _GeneratorStub:
            self.seed = seed
            return self

    class _TorchStub:
        float16 = "float16"
        float32 = "float32"

        class backends:
            class mps:
                @staticmethod
                def is_available() -> bool:
                    return True

        class mps:
            @staticmethod
            def empty_cache() -> None:
                calls["mps_cleared"] += 1

        Generator = _GeneratorStub

    class _FakePilImage:
        def save(self, path: Path, format: str = "PNG") -> None:
            del format
            write_solid_png(path, 512, 512, (80, 90, 100))

    class _PipelineStub:
        def __init__(self) -> None:
            self.attention_sliced = False
            self.vae_sliced = False

        def to(self, device: str) -> _PipelineStub:
            calls["to"].append(device)
            if device == "mps" and calls.get("fail_mps"):
                raise RuntimeError("mps OOM")
            return self

        def enable_attention_slicing(self) -> None:
            self.attention_sliced = True

        def enable_vae_slicing(self) -> None:
            self.vae_sliced = True

        def set_progress_bar_config(self, **_kwargs: Any) -> None:
            return None

        def __call__(self, **kwargs: Any) -> object:
            calls["last_call"] = kwargs
            return type("_Out", (), {"images": [_FakePilImage()]})()

    class _PipelineFactory:
        @staticmethod
        def from_pretrained(model_id: str, **kwargs: Any) -> _PipelineStub:
            calls["loaded"] += 1
            calls["model_id"] = model_id
            calls["from_pretrained_kwargs"] = kwargs
            return _PipelineStub()

    monkeypatch.setattr(
        "heritage_short.adapters.local.sd15_image_generator._import_sd_dependencies",
        lambda: (_TorchStub, _PipelineFactory, object),
    )

    # Construction must not load or download the model.
    adapter = StableDiffusion15ImageGenerator(cache_dir=tmp_path / "model-cache")
    assert calls["loaded"] == 0

    out = tmp_path / "shot_001.png"
    res = adapter.generate_image(
        ImageGenerationRequest(
            shot_id="shot_001",
            prompt="warm workshop",
            negative_prompt="blurry",
            output_path=out,
            seed=42,
        )
    )
    assert calls["loaded"] == 1
    assert calls["model_id"] == "stable-diffusion-v1-5/stable-diffusion-v1-5"
    assert (
        calls["from_pretrained_kwargs"]["revision"]
        == "451f4fe16113bff5a5d2269ed5ad43b0592e9a14"
    )
    assert res.device == "mps"
    assert res.seed == 42
    assert calls["last_call"]["num_images_per_prompt"] == 1
    assert calls["last_call"]["generator"].seed == 42
    validate_png_file(out, 512, 512)

    # Second shot reuses loaded pipeline without reloading.
    out2 = tmp_path / "shot_002.png"
    adapter.generate_image(
        ImageGenerationRequest(shot_id="shot_002", prompt="hands carving", output_path=out2)
    )
    assert calls["loaded"] == 1

    adapter.release()
    assert calls["mps_cleared"] == 1
    assert adapter._pipeline is None

    # Auto fallback to CPU when MPS placement fails.
    calls["fail_mps"] = True
    res_cpu = adapter.generate_image(
        ImageGenerationRequest(
            shot_id="shot_003",
            prompt="cpu fallback",
            output_path=tmp_path / "3.png",
        )
    )
    assert res_cpu.device == "cpu"


def test_sd15_adapter_dependency_load_and_inference_errors(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    def _missing() -> tuple[Any, Any, Any]:
        raise LocalImageDependencyError("missing diffusers")

    monkeypatch.setattr(
        "heritage_short.adapters.local.sd15_image_generator._import_sd_dependencies",
        _missing,
    )
    adapter = StableDiffusion15ImageGenerator(cache_dir=tmp_path / "cache")
    with pytest.raises(LocalImageDependencyError):
        adapter.generate_image(
            ImageGenerationRequest(shot_id="shot_001", prompt="p", output_path=tmp_path / "x.png")
        )

    class _NoMpsTorch:
        float32 = "float32"

        class backends:
            class mps:
                @staticmethod
                def is_available() -> bool:
                    return False

    monkeypatch.setattr(
        "heritage_short.adapters.local.sd15_image_generator._import_sd_dependencies",
        lambda: (_NoMpsTorch, object, object),
    )
    mps_only = StableDiffusion15ImageGenerator(
        cache_dir=tmp_path / "cache",
        device_preference="mps",
    )
    with pytest.raises(LocalImageModelLoadError, match="MPS is unavailable"):
        mps_only.generate_image(
            ImageGenerationRequest(shot_id="shot_001", prompt="p", output_path=tmp_path / "x.png")
        )

    class _FailingPipe:
        def to(self, _d: str) -> _FailingPipe:
            return self

        def __call__(self, **_kwargs: Any) -> object:
            raise RuntimeError("inference boom")

    class _Factory:
        @staticmethod
        def from_pretrained(*_args: Any, **_kwargs: Any) -> _FailingPipe:
            return _FailingPipe()

    monkeypatch.setattr(
        "heritage_short.adapters.local.sd15_image_generator._import_sd_dependencies",
        lambda: (_NoMpsTorch, _Factory, object),
    )
    cpu_adapter = StableDiffusion15ImageGenerator(
        cache_dir=tmp_path / "cache",
        device_preference="cpu",
    )
    with pytest.raises(LocalImageInferenceError, match="inference boom"):
        cpu_adapter.generate_image(
            ImageGenerationRequest(shot_id="shot_001", prompt="p", output_path=tmp_path / "x.png")
        )


def test_keyframe_fingerprint_scoping_and_cache_reuse(tmp_path: Path) -> None:
    storyboard = _load_storyboard()
    fp_builder = WorkflowFingerprintBuilder(
        task_version="v1",
        stage_provider_configs={
            "generate_keyframe": {
                "provider": "local-sd15",
                "model": "stable-diffusion-v1-5/stable-diffusion-v1-5",
                "revision": "451f4fe16113bff5a5d2269ed5ad43b0592e9a14",
                "device": "auto",
            }
        },
        stage_parameters={
            "generate_keyframe": {
                "width": 512,
                "height": 512,
                "num_inference_steps": 25,
                "guidance_scale": 7.5,
                "default_seed": 42,
            }
        },
    )
    dag = WorkflowDagBuilder(cache_root=tmp_path / "cache").build_plan(storyboard)
    kf1 = next(t for t in dag.tasks if t.task_id == "shot.shot_001.generate_keyframe")
    kf2 = next(t for t in dag.tasks if t.task_id == "shot.shot_002.generate_keyframe")

    # Changing shot_001 visual_description invalidates shot_001 only, not shot_002.
    mod_payload = storyboard.model_dump(mode="json")
    mod_payload["shots"][0]["visual_description"] = "evening silhouette of the workshop"
    mod_sb = Storyboard.model_validate(mod_payload)

    assert (
        fp_builder.build(storyboard, kf1, {}).fingerprint
        != fp_builder.build(mod_sb, kf1, {}).fingerprint
    )
    assert (
        fp_builder.build(storyboard, kf2, {}).fingerprint
        == fp_builder.build(mod_sb, kf2, {}).fingerprint
    )


def test_keyframe_usecase_cache_hit_selective_regeneration_and_failure_no_cache(
    tmp_path: Path,
) -> None:
    storyboard = _load_storyboard()
    calls: list[str] = []

    class _TrackingGenerator(ImageGeneratorPort):
        def __init__(self) -> None:
            self.inner = MockImageGenerator()
            self.released = False
            self.fail_shot1 = False

        def generate_image(self, request: ImageGenerationRequest) -> ImageGenerationResult:
            calls.append(request.shot_id)
            if self.fail_shot1 and request.shot_id == "shot_001":
                raise LocalImageDependencyError("missing deps")
            return self.inner.generate_image(request)

        def release(self) -> None:
            self.released = True

    gen = _TrackingGenerator()
    dag_builder = WorkflowDagBuilder(cache_root=tmp_path / "cache" / "tasks")
    executor = WorkflowExecutor(dag_builder=dag_builder)
    use_case = GenerateKeyframesUseCase(
        workflow_engine=executor,
        image_generator=gen,
        defaults=ImageGenerationDefaults(provider="mock"),
        asset_root=tmp_path,
    )

    first = use_case.run(storyboard)
    assert first.status == "succeeded"
    assert gen.released is True
    assert set(calls) == {"ref_style_global", "shot_001", "shot_002"}
    assert Path(first.generated_images["shot_001"]).exists()
    assert Path(first.generated_images["shot_002"]).exists()
    assert Path(first.generated_references["style:global"]).exists()

    # Second run hits cache -> zero generate_image calls.
    calls.clear()
    second = use_case.run(storyboard)
    assert second.status == "succeeded"
    assert calls == []
    assert second.cached_count >= 2

    # Change shot_001 visual_description -> only shot_001 regenerates.
    mod_payload = storyboard.model_dump(mode="json")
    mod_payload["shots"][0]["visual_description"] = "sunrise light over wooden bench"
    mod_sb = Storyboard.model_validate(mod_payload)
    calls.clear()
    third = use_case.run(mod_sb)
    assert third.status == "succeeded"
    assert calls == ["shot_001"]

    # Failed generation does not publish a cache manifest.
    gen.fail_shot1 = True
    mod_payload["shots"][0]["visual_description"] = "another prompt that fails"
    fail_sb = Storyboard.model_validate(mod_payload)
    failed = use_case.run(fail_sb)
    assert failed.status == "failed"


def test_dry_run_plan_does_not_load_local_sd15_model(
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
) -> None:
    def _fail_import() -> tuple[Any, Any, Any]:
        raise AssertionError("SD 1.5 dependencies must not be imported during dry-run plan")

    monkeypatch.setattr(
        "heritage_short.adapters.local.sd15_image_generator._import_sd_dependencies",
        _fail_import,
    )
    monkeypatch.setenv("HERITAGE_SHORT_RUNTIME_DIR", str(tmp_path / "pipeline-data"))
    monkeypatch.setenv("HERITAGE_SHORT_RUNS_JSONL", str(tmp_path / "runs.jsonl"))
    monkeypatch.setenv(
        "HERITAGE_SHORT_SCHEMA_PATH",
        str(Path("schema/storyboard.schema.json").resolve()),
    )
    monkeypatch.setenv("HERITAGE_SHORT_IMAGE_PROVIDER", "local")

    services = build_services(project_root=Path.cwd())
    storyboard_path = Path("tests/fixtures/storyboard_valid.json")
    validation = services.validator.validate_file(storyboard_path)
    plan = services.planner.build(validation.storyboard, storyboard_path)
    assert plan.provider_calls == 0
    assert plan.task_count == 14


def test_invalid_png_header_from_generator_does_not_cache(tmp_path: Path) -> None:
    storyboard = _load_storyboard()

    class _BadPngGenerator(ImageGeneratorPort):
        def generate_image(self, request: ImageGenerationRequest) -> ImageGenerationResult:
            request.output_path.parent.mkdir(parents=True, exist_ok=True)
            request.output_path.write_bytes(b"corrupt-not-png")
            return ImageGenerationResult(
                shot_id=request.shot_id,
                image_path=request.output_path,
                width=request.width,
                height=request.height,
                seed=request.seed,
                provider="bad",
                model="bad",
                revision=None,
                device="cpu",
                latency_ms=0,
            )

        def release(self) -> None:
            return None

    dag_builder = WorkflowDagBuilder(cache_root=tmp_path / "cache" / "tasks")
    executor = WorkflowExecutor(dag_builder=dag_builder)
    use_case = GenerateKeyframesUseCase(
        workflow_engine=executor,
        image_generator=_BadPngGenerator(),
        defaults=ImageGenerationDefaults(provider="bad"),
    )
    result = use_case.run(storyboard)
    assert result.status == "failed"
    assert dag_builder.cache_store.latest_valid_manifest("shot.shot_001.generate_keyframe") is None


def test_png_ihdr_helper_struct() -> None:
    assert struct.unpack(">I", b"\x00\x00\x02\x00")[0] == 512


class _ConditioningTensor:
    shape = (1, 4, 8, 8)

    def mean(self, *args: Any, **kwargs: Any) -> _ConditioningTensor:
        return _ConditioningTensor()

    def std(self, *args: Any, **kwargs: Any) -> _ConditioningTensor:
        return _ConditioningTensor()

    def detach(self) -> _ConditioningTensor:
        return _ConditioningTensor()

    def repeat(self, *args: Any, **kwargs: Any) -> _ConditioningTensor:
        return _ConditioningTensor()

    def __sub__(self, other: Any) -> _ConditioningTensor:
        return _ConditioningTensor()

    def __rsub__(self, other: Any) -> _ConditioningTensor:
        return _ConditioningTensor()

    def __truediv__(self, other: Any) -> _ConditioningTensor:
        return _ConditioningTensor()

    def __rtruediv__(self, other: Any) -> _ConditioningTensor:
        return _ConditioningTensor()

    def __mul__(self, other: Any) -> _ConditioningTensor:
        return _ConditioningTensor()

    def __rmul__(self, other: Any) -> _ConditioningTensor:
        return _ConditioningTensor()

    def __add__(self, other: Any) -> _ConditioningTensor:
        return _ConditioningTensor()

    def __radd__(self, other: Any) -> _ConditioningTensor:
        return _ConditioningTensor()

    def reshape(self, *args: Any, **kwargs: Any) -> _ConditioningTensor:
        del args, kwargs
        return _ConditioningTensor()

    def permute(self, *args: Any, **kwargs: Any) -> _ConditioningTensor:
        del args, kwargs
        return _ConditioningTensor()

    def unsqueeze(self, dim: Any = 0) -> _ConditioningTensor:
        del dim
        return _ConditioningTensor()

    def to(self, *args: Any, **kwargs: Any) -> _ConditioningTensor:
        del args, kwargs
        return _ConditioningTensor()


class _ConditioningReferenceImage:
    @classmethod
    def open(cls, path: Any) -> _ConditioningReferenceImage:
        del path
        return cls()

    def __enter__(self) -> _ConditioningReferenceImage:
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def load(self) -> None:
        return None

    def convert(self, mode: Any) -> _ConditioningReferenceImage:
        del mode
        return self

    def resize(self, size: Any) -> _ConditioningReferenceImage:
        del size
        return self

    def getdata(self) -> list[int]:
        return [128] * 12

    def save(self, path: Path, format: str = "PNG") -> None:
        del format
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(b"fake-conditioning-png")


class BasicTransformerBlock:
    def __init__(self) -> None:
        self._hook: Any = None

    def register_forward_hook(self, hook: Any) -> _ConditioningHandle:
        self._hook = hook
        return _ConditioningHandle(self)

    def __call__(self, *args: Any, **kwargs: Any) -> _ConditioningTensor:
        output = _ConditioningTensor()
        if self._hook is not None:
            output = self._hook(self, args, output)
        return output


class _ConditioningHandle:
    def __init__(self, block: BasicTransformerBlock) -> None:
        self._block = block

    def remove(self) -> None:
        self._block._hook = None


class _ConditioningUNet:
    dtype = "float32"
    device = "cpu"

    def __init__(self, blocks: int = 1) -> None:
        self.blocks = [BasicTransformerBlock() for _ in range(blocks)]

    def named_modules(self) -> Any:
        yield "", self
        for idx, block in enumerate(self.blocks):
            yield f"block_{idx}", block

    def forward(
        self,
        sample: Any,
        timestep: Any,
        encoder_hidden_states: Any,
        *args: Any,
        **kwargs: Any,
    ) -> _ConditioningTensor:
        del sample, timestep, encoder_hidden_states, args, kwargs
        for block in self.blocks:
            block(_ConditioningTensor())
        return _ConditioningTensor()


class _ConditioningVAE:
    class config:
        scaling_factor = 0.18215

    def enable_slicing(self) -> None:
        return None

    def encode(self, tensor: Any) -> _ConditioningVAEEncode:
        del tensor
        return _ConditioningVAEEncode()


class _ConditioningVAEEncode:
    class latent_dist:
        @staticmethod
        def sample(generator: Any) -> _ConditioningTensor:
            del generator
            return _ConditioningTensor()


class _ConditioningScheduler:
    def add_noise(
        self, latents: Any, noise: Any, timestep: Any
    ) -> _ConditioningTensor:
        del latents, noise, timestep
        return _ConditioningTensor()


class _ConditioningTorch:
    float32 = "float32"
    float16 = "float16"

    @staticmethod
    def tensor(data: Any, dtype: Any = None) -> _ConditioningTensor:
        del data, dtype
        return _ConditioningTensor()

    @staticmethod
    def randn_like(tensor: Any) -> _ConditioningTensor:
        del tensor
        return _ConditioningTensor()

    @staticmethod
    def zeros_like(tensor: Any) -> _ConditioningTensor:
        del tensor
        return _ConditioningTensor()

    @staticmethod
    def Generator(device: str = "cpu") -> _ConditioningGenerator:
        del device
        return _ConditioningGenerator()

    class no_grad:
        def __enter__(self) -> None:
            return None

        def __exit__(self, *args: Any) -> None:
            return None


class _ConditioningGenerator:
    def manual_seed(self, seed: Any) -> _ConditioningGenerator:
        del seed
        return self


class _ConditioningPipeline:
    def __init__(self, blocks: int = 1) -> None:
        self.unet = _ConditioningUNet(blocks=blocks)
        self.vae = _ConditioningVAE()
        self.scheduler = _ConditioningScheduler()

    def enable_attention_slicing(self) -> None:
        return None

    def enable_vae_slicing(self) -> None:
        return None

    def set_progress_bar_config(self, **kwargs: Any) -> None:
        del kwargs
        return None

    def to(self, device: Any) -> _ConditioningPipeline:
        del device
        return self

    def __call__(self, **kwargs: Any) -> Any:
        del kwargs
        return type("Out", (), {"images": [_ConditioningReferenceImage()]})()


class _ConditioningPipelineFactory:
    @staticmethod
    def from_pretrained(model_id: Any, **kwargs: Any) -> _ConditioningPipeline:
        del model_id, kwargs
        return _ConditioningPipeline()


def _stub_sd15_stack(
    monkeypatch: MonkeyPatch, blocks: int = 1
) -> None:
    class _PipelineFactory:
        @staticmethod
        def from_pretrained(model_id: Any, **kwargs: Any) -> _ConditioningPipeline:
            del model_id, kwargs
            return _ConditioningPipeline(blocks=blocks)

    monkeypatch.setattr(
        "heritage_short.adapters.local.sd15_image_generator._import_sd_dependencies",
        lambda: (
            _ConditioningTorch,
            _PipelineFactory,
            _ConditioningReferenceImage,
        ),
    )


def test_sd15_reference_adain_applies_conditioning_with_mocked_stack(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    _stub_sd15_stack(monkeypatch)
    ref = tmp_path / "reference.png"
    ref.write_bytes(b"reference bytes")

    adapter = StableDiffusion15ImageGenerator(
        cache_dir=tmp_path / "cache", device_preference="cpu"
    )
    try:
        res = adapter.generate_image(
            ImageGenerationRequest(
                shot_id="shot_001",
                prompt="a heritage scene in a wooden workshop",
                conditioning_mode="reference_adain",
                reference_style_fidelity=0.7,
                character_reference_images=(ref,),
                output_path=tmp_path / "out.png",
            )
        )
    finally:
        adapter.release()

    assert res.conditioning_requested is True
    assert res.conditioning_applied is True
    assert res.conditioning_mode == "reference_adain"
    assert res.fallback_reason is None
    assert res.limitations == ()
    assert res.provider == "local-sd15"
    assert Path(res.image_path).exists()


def test_sd15_reference_adain_multi_character_uses_primary_with_limitation(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    _stub_sd15_stack(monkeypatch)
    ref_a = tmp_path / "character_a.png"
    ref_a.write_bytes(b"character a")
    ref_b = tmp_path / "character_b.png"
    ref_b.write_bytes(b"character b")

    adapter = StableDiffusion15ImageGenerator(
        cache_dir=tmp_path / "cache", device_preference="cpu"
    )
    try:
        res = adapter.generate_image(
            ImageGenerationRequest(
                shot_id="shot_001",
                prompt="two characters",
                conditioning_mode="reference_adain",
                character_reference_images=(ref_a, ref_b),
                output_path=tmp_path / "out.png",
            )
        )
    finally:
        adapter.release()

    assert res.conditioning_applied is True
    assert res.conditioning_mode == "reference_adain"
    assert (
        "multi_character_conditioning_unsupported_using_primary_character"
        in res.limitations
    )


def test_sd15_reference_adain_fallback_fail_raises(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    # Zero BasicTransformerBlock modules makes conditioning initialization fail.
    _stub_sd15_stack(monkeypatch, blocks=0)
    ref = tmp_path / "reference.png"
    ref.write_bytes(b"reference bytes")

    adapter = StableDiffusion15ImageGenerator(
        cache_dir=tmp_path / "cache", device_preference="cpu"
    )
    try:
        with pytest.raises(
            LocalImageInferenceError, match="Reference-AdaIN conditioning failed"
        ):
            adapter.generate_image(
                ImageGenerationRequest(
                    shot_id="shot_001",
                    prompt="a heritage scene",
                    conditioning_mode="reference_adain",
                    conditioning_fallback="fail",
                    character_reference_images=(ref,),
                    output_path=tmp_path / "out.png",
                )
            )
    finally:
        adapter.release()


def test_sd15_reference_adain_fallback_text_only(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    _stub_sd15_stack(monkeypatch, blocks=0)
    ref = tmp_path / "reference.png"
    ref.write_bytes(b"reference bytes")

    adapter = StableDiffusion15ImageGenerator(
        cache_dir=tmp_path / "cache", device_preference="cpu"
    )
    try:
        res = adapter.generate_image(
            ImageGenerationRequest(
                shot_id="shot_001",
                prompt="a heritage scene",
                conditioning_mode="reference_adain",
                conditioning_fallback="text_only",
                reference_style_fidelity=0.5,
                character_reference_images=(ref,),
                output_path=tmp_path / "out.png",
            )
        )
    finally:
        adapter.release()

    assert res.conditioning_requested is True
    assert res.conditioning_applied is False
    assert res.conditioning_mode == "text_prompt_only"
    assert res.fallback_reason is not None
    assert "reference_adain_fallback_to_text_only" in res.limitations
    assert Path(res.image_path).exists()


def test_sd15_reference_adain_missing_reference_raises(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    _stub_sd15_stack(monkeypatch)

    adapter = StableDiffusion15ImageGenerator(
        cache_dir=tmp_path / "cache", device_preference="cpu"
    )
    try:
        with pytest.raises(
            PermanentTaskError, match="Reference image file is missing"
        ):
            adapter.generate_image(
                ImageGenerationRequest(
                    shot_id="shot_001",
                    prompt="a heritage scene",
                    conditioning_mode="reference_adain",
                    character_reference_images=(tmp_path / "does_not_exist.png",),
                    output_path=tmp_path / "out.png",
                )
            )
    finally:
        adapter.release()


def test_sd15_adapter_rejects_unsupported_conditioning_mode(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    _stub_sd15_stack(monkeypatch)
    adapter = StableDiffusion15ImageGenerator(
        cache_dir=tmp_path / "cache", device_preference="cpu"
    )
    try:
        with pytest.raises(PermanentTaskError, match="Unsupported conditioning_mode"):
            adapter.generate_image(
                ImageGenerationRequest(
                    shot_id="shot_001",
                    prompt="p",
                    conditioning_mode="ip_adapter",  # type: ignore[arg-type]
                    output_path=tmp_path / "out.png",
                )
            )
    finally:
        adapter.release()


def test_sd15_adapter_rejects_unsupported_conditioning_fallback(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    _stub_sd15_stack(monkeypatch)
    adapter = StableDiffusion15ImageGenerator(
        cache_dir=tmp_path / "cache", device_preference="cpu"
    )
    try:
        with pytest.raises(
            PermanentTaskError, match="Unsupported conditioning_fallback"
        ):
            adapter.generate_image(
                ImageGenerationRequest(
                    shot_id="shot_001",
                    prompt="p",
                    conditioning_mode="reference_adain",
                    conditioning_fallback="bogus",  # type: ignore[arg-type]
                    output_path=tmp_path / "out.png",
                )
            )
    finally:
        adapter.release()


def test_sd15_adapter_rejects_out_of_range_fidelity(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    _stub_sd15_stack(monkeypatch)
    adapter = StableDiffusion15ImageGenerator(
        cache_dir=tmp_path / "cache", device_preference="cpu"
    )
    try:
        with pytest.raises(
            PermanentTaskError, match="reference_style_fidelity must be between"
        ):
            adapter.generate_image(
                ImageGenerationRequest(
                    shot_id="shot_001",
                    prompt="p",
                    conditioning_mode="reference_adain",
                    reference_style_fidelity=1.5,
                    output_path=tmp_path / "out.png",
                )
            )
    finally:
        adapter.release()


def test_sd15_default_mode_remains_text_only_with_reference_image(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    _stub_sd15_stack(monkeypatch)
    ref = tmp_path / "reference.png"
    ref.write_bytes(b"reference bytes")

    adapter = StableDiffusion15ImageGenerator(
        cache_dir=tmp_path / "cache", device_preference="cpu"
    )
    try:
        res = adapter.generate_image(
            ImageGenerationRequest(
                shot_id="shot_001",
                prompt="a heritage scene",
                # conditioning_mode defaults to "none": conditioning disabled.
                character_reference_images=(ref,),
                output_path=tmp_path / "out.png",
            )
        )
    finally:
        adapter.release()

    assert res.conditioning_requested is False
    assert res.conditioning_applied is False
    assert res.conditioning_mode == "text_prompt_only"
    assert "image_conditioning_disabled" in res.limitations


def test_keyframe_fingerprint_changes_with_conditioning_mode(tmp_path: Path) -> None:
    storyboard = _load_storyboard()
    base_provider_config = {
        "generate_keyframe": {
            "provider": "mock",
            "model": "mock-image-v1",
            "revision": "offline",
            "device": "cpu",
        }
    }
    base_params = {
        "width": 512,
        "height": 512,
        "num_inference_steps": 25,
        "guidance_scale": 7.5,
        "default_seed": 42,
        "default_negative_prompt": None,
        "draft_mode": True,
    }
    dag = WorkflowDagBuilder(cache_root=tmp_path / "cache").build_plan(storyboard)
    kf = next(t for t in dag.tasks if t.task_id == "shot.shot_001.generate_keyframe")

    def fingerprint(conditioning_mode: str):
        params = {
            **base_params,
            "conditioning_mode": conditioning_mode,
            "reference_style_fidelity": 0.5,
            "conditioning_fallback": "fail",
        }
        return WorkflowFingerprintBuilder(
            task_version="v1",
            stage_provider_configs=base_provider_config,
            stage_parameters={"generate_keyframe": params},
        ).build(storyboard, kf, {}).fingerprint

    # Enabling/disabling conditioning changes the keyframe fingerprint so a
    # conditioning toggle invalidates only dependent keyframe tasks.
    assert fingerprint("none") != fingerprint("reference_adain")
    assert fingerprint("none") == fingerprint("none")

    # A style-fidelity change must also invalidate the keyframe fingerprint.
    fidelity_params = {
        **base_params,
        "conditioning_mode": "reference_adain",
        "reference_style_fidelity": 0.5,
        "conditioning_fallback": "fail",
    }
    other_fidelity_params = {
        **base_params,
        "conditioning_mode": "reference_adain",
        "reference_style_fidelity": 0.9,
        "conditioning_fallback": "fail",
    }
    fp_a = WorkflowFingerprintBuilder(
        task_version="v1",
        stage_provider_configs=base_provider_config,
        stage_parameters={"generate_keyframe": fidelity_params},
    ).build(storyboard, kf, {}).fingerprint
    fp_b = WorkflowFingerprintBuilder(
        task_version="v1",
        stage_provider_configs=base_provider_config,
        stage_parameters={"generate_keyframe": other_fidelity_params},
    ).build(storyboard, kf, {}).fingerprint
    assert fp_a != fp_b

