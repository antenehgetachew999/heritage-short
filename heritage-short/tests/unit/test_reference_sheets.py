from __future__ import annotations

import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

from pytest import MonkeyPatch
from typer.testing import CliRunner

from heritage_short.adapters.local.sd15_image_generator import StableDiffusion15ImageGenerator
from heritage_short.adapters.mock.image_generator import MockImageGenerator
from heritage_short.application.generate_keyframes import (
    GenerateKeyframesUseCase,
    ImageGenerationDefaults,
    build_character_reference_prompt,
    build_style_reference_prompt,
    validate_png_file,
)
from heritage_short.application.ports.workflow_engine import (
    WorkflowDryRunRequest,
)
from heritage_short.domain.models import CharacterDefinition, Storyboard
from heritage_short.domain.references import (
    STYLE_REFERENCE_TASK_ID,
    character_reference_task_id,
    resolve_shot_characters,
)
from heritage_short.interfaces.cli.app import app
from heritage_short.ports.image_generator import (
    ImageGenerationRequest,
    ImageGenerationResult,
    ImageGeneratorPort,
)
from heritage_short.workflow.dag_builder import WorkflowDagBuilder
from heritage_short.workflow.executor import WorkflowExecutor


def _two_character_storyboard() -> Storyboard:
    payload = json.loads(Path("tests/fixtures/storyboard_valid.json").read_text(encoding="utf-8"))
    payload["characters"] = [
        {
            "character_id": "sara",
            "name": "Aunt Sara",
            "description": "Elder family historian wearing a woven shawl.",
            "reference_asset": None,
        },
        {
            "character_id": "dawit",
            "name": "Uncle Dawit",
            "description": "Retired carpenter with silver glasses.",
            "reference_asset": None,
        },
    ]
    payload["shots"][0]["visual_description"] = "Aunt Sara opens the cedar photo chest."
    payload["shots"][0]["image_prompt"] = "elder woman opening wooden photo chest"
    payload["shots"][1]["visual_description"] = "Uncle Dawit tunes a wooden krar."
    payload["shots"][1]["image_prompt"] = "carpenter tuning traditional instrument"
    # Add a third shot with no characters
    shot3 = dict(payload["shots"][1])
    shot3["shot_id"] = "shot_003"
    shot3["sequence"] = 3
    shot3["visual_description"] = "Morning sunlight across an empty wooden table."
    shot3["image_prompt"] = "sunlit wooden table with folded letters"
    payload["shots"].append(shot3)
    return Storyboard.model_validate(payload)


def test_reference_prompt_construction_and_insufficient_info() -> None:
    sb = _two_character_storyboard()
    style_prompt = build_style_reference_prompt(sb)
    char_prompt = build_character_reference_prompt(sb.characters[0])

    assert sb.global_style.visual_style in style_prompt
    assert sb.global_style.continuity_notes in style_prompt
    assert "Aunt Sara" in char_prompt
    assert "woven shawl" in char_prompt

    blank_char = CharacterDefinition(character_id="x", name="   ", description="   ")
    assert build_character_reference_prompt(blank_char) == ""

    blank_style_payload = sb.model_dump(mode="json")
    blank_style_payload["global_style"]["visual_style"] = "   "
    blank_style_payload["global_style"]["continuity_notes"] = "   "
    blank_style_sb = Storyboard.model_validate(blank_style_payload)
    assert build_style_reference_prompt(blank_style_sb) == ""


def test_resolve_shot_characters_supports_overrides_and_whole_word_matching() -> None:
    sb = _two_character_storyboard()
    assert [c.character_id for c in resolve_shot_characters(sb, sb.shots[0])] == ["sara"]
    assert [c.character_id for c in resolve_shot_characters(sb, sb.shots[1])] == ["dawit"]
    assert resolve_shot_characters(sb, sb.shots[2]) == ()

    # Explicit overrides take precedence (including empty list).
    payload = sb.model_dump(mode="json")
    payload["shots"][0]["overrides"] = {"character_ids": []}
    payload["shots"][2]["overrides"] = {"character_ids": ["dawit", "sara"]}
    sb_override = Storyboard.model_validate(payload)

    assert resolve_shot_characters(sb_override, sb_override.shots[0]) == ()
    assert [c.character_id for c in resolve_shot_characters(sb_override, sb_override.shots[2])] == [
        "dawit",
        "sara",
    ]


def test_dag_dependencies_and_selective_character_and_style_invalidation(tmp_path: Path) -> None:
    sb = _two_character_storyboard()
    dag_builder = WorkflowDagBuilder(cache_root=tmp_path / "cache" / "tasks", asset_root=tmp_path)
    dag = dag_builder.build_plan(sb)
    by_id = {task.task_id: task for task in dag.tasks}

    assert by_id[STYLE_REFERENCE_TASK_ID].dependencies == ("global.validate_storyboard",)
    assert by_id[character_reference_task_id("sara")].dependencies == (
        "global.validate_storyboard",
    )
    assert by_id[character_reference_task_id("dawit")].dependencies == (
        "global.validate_storyboard",
    )
    assert by_id["shot.shot_001.generate_keyframe"].dependencies == (
        STYLE_REFERENCE_TASK_ID,
        character_reference_task_id("sara"),
    )
    assert by_id["shot.shot_002.generate_keyframe"].dependencies == (
        STYLE_REFERENCE_TASK_ID,
        character_reference_task_id("dawit"),
    )
    assert by_id["shot.shot_003.generate_keyframe"].dependencies == (STYLE_REFERENCE_TASK_ID,)

    calls: list[ImageGenerationRequest] = []

    class _RecordingGenerator(ImageGeneratorPort):
        def __init__(self) -> None:
            self.inner = MockImageGenerator()

        def generate_image(self, request: ImageGenerationRequest) -> ImageGenerationResult:
            calls.append(request)
            return self.inner.generate_image(request)

        def release(self) -> None:
            return None

    executor = WorkflowExecutor(dag_builder=dag_builder)
    use_case = GenerateKeyframesUseCase(
        workflow_engine=executor,
        image_generator=_RecordingGenerator(),
        defaults=ImageGenerationDefaults(provider="mock"),
        asset_root=tmp_path,
    )

    first = use_case.run(sb)
    assert first.status == "succeeded"
    assert first.succeeded_count == 7  # validate + style + 2 chars + 3 shots
    assert set(first.generated_references.keys()) == {
        "style:global",
        "character:sara",
        "character:dawit",
    }
    for ref_path in first.generated_references.values():
        validate_png_file(Path(ref_path), 512, 512)

    # Verify conditioning inputs were resolved per shot.
    by_req = {req.shot_id: req for req in calls}
    assert by_req["shot_001"].style_reference_image == Path(
        first.generated_references["style:global"]
    )
    assert by_req["shot_001"].character_reference_images == (
        Path(first.generated_references["character:sara"]),
    )
    assert by_req["shot_002"].character_reference_images == (
        Path(first.generated_references["character:dawit"]),
    )
    assert by_req["shot_003"].character_reference_images == ()

    # Re-run unchanged -> 100% cache hit.
    calls.clear()
    second = use_case.run(sb)
    assert second.status == "succeeded"
    assert calls == []
    assert second.cached_count == 7

    # Edit only Aunt Sara's description -> only character.sara and shot_001 regenerate!
    sara_edit = sb.model_dump(mode="json")
    sara_edit["characters"][0]["description"] = "Elder family historian wearing a blue scarf."
    sb_sara_edit = Storyboard.model_validate(sara_edit)
    calls.clear()
    third = use_case.run(sb_sara_edit)
    assert third.status == "succeeded"
    assert [req.shot_id for req in calls] == ["ref_char_sara", "shot_001"]
    assert third.cached_count == 5

    # Edit global_style -> style sheet + all 3 keyframes regenerate, characters stay cached!
    style_edit = sb_sara_edit.model_dump(mode="json")
    style_edit["global_style"]["visual_style"] = "cool archival monochrome"
    sb_style_edit = Storyboard.model_validate(style_edit)
    calls.clear()
    fourth = use_case.run(sb_style_edit)
    assert fourth.status == "succeeded"
    assert calls[0].shot_id == "ref_style_global"
    assert {req.shot_id for req in calls} == {
        "ref_style_global",
        "shot_001",
        "shot_002",
        "shot_003",
    }
    assert fourth.cached_count == 3  # validate + sara + dawit


def test_insufficient_reference_info_does_not_fabricate_or_call_generator(tmp_path: Path) -> None:
    sb = _two_character_storyboard()
    payload = sb.model_dump(mode="json")
    payload["characters"][0]["description"] = "   "
    sb_blank = Storyboard.model_validate(payload)

    calls: list[str] = []

    class _TrackingGenerator(ImageGeneratorPort):
        def __init__(self) -> None:
            self.inner = MockImageGenerator()

        def generate_image(self, request: ImageGenerationRequest) -> ImageGenerationResult:
            calls.append(request.shot_id)
            return self.inner.generate_image(request)

        def release(self) -> None:
            return None

    dag_builder = WorkflowDagBuilder(cache_root=tmp_path / "cache" / "tasks", asset_root=tmp_path)
    executor = WorkflowExecutor(dag_builder=dag_builder)
    use_case = GenerateKeyframesUseCase(
        workflow_engine=executor,
        image_generator=_TrackingGenerator(),
        defaults=ImageGenerationDefaults(provider="mock"),
        asset_root=tmp_path,
    )
    result = use_case.run(sb_blank, target_stages=("prepare_reference_sheet",))
    assert result.status == "succeeded"
    assert "ref_char_sara" not in calls
    assert "character:sara" not in result.generated_references
    assert "character:dawit" in result.generated_references


def test_missing_character_reference_asset_fails_with_permanent_error(tmp_path: Path) -> None:
    sb = _two_character_storyboard()
    payload = sb.model_dump(mode="json")
    payload["characters"][0]["reference_asset"] = "refs/does_not_exist.png"
    sb_missing = Storyboard.model_validate(payload)

    dag_builder = WorkflowDagBuilder(cache_root=tmp_path / "cache" / "tasks", asset_root=tmp_path)
    executor = WorkflowExecutor(dag_builder=dag_builder)
    use_case = GenerateKeyframesUseCase(
        workflow_engine=executor,
        image_generator=MockImageGenerator(),
        defaults=ImageGenerationDefaults(provider="mock"),
        asset_root=tmp_path,
    )
    result = use_case.run(sb_missing, target_stages=("prepare_reference_sheet",))
    assert result.status == "failed"


def test_sd15_reports_capability_limitation_honestly_when_reference_images_provided(
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
) -> None:
    class _FakeImage:
        def save(self, path: Path, format: str = "PNG") -> None:
            del format
            from heritage_short.adapters.mock.image_generator import write_solid_png

            write_solid_png(path, 512, 512, (20, 40, 60))

    class _FakePipe:
        def to(self, device: str) -> _FakePipe:
            del device
            return self

        def enable_attention_slicing(self) -> None:
            return None

        def enable_vae_slicing(self) -> None:
            return None

        def __call__(self, **kwargs: Any) -> Any:
            del kwargs
            return type("Out", (), {"images": [_FakeImage()]})()

    class _FakeSD:
        @classmethod
        def from_pretrained(cls, model_id: str, **kwargs: Any) -> _FakePipe:
            del model_id, kwargs
            return _FakePipe()

    fake_torch = ModuleType("torch")
    fake_torch.float32 = "float32"  # type: ignore[attr-defined]
    fake_torch.backends = type(  # type: ignore[attr-defined]
        "B", (), {"mps": type("M", (), {"is_available": staticmethod(lambda: False)})()}
    )()

    class _Gen:
        def manual_seed(self, seed: int) -> _Gen:
            del seed
            return self

    fake_torch.Generator = lambda device="cpu": _Gen()  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(
        sys.modules,
        "diffusers",
        type("D", (), {"StableDiffusionPipeline": _FakeSD})(),
    )
    monkeypatch.setitem(sys.modules, "PIL", type("P", (), {"Image": object})())

    adapter = StableDiffusion15ImageGenerator(cache_dir=tmp_path / "cache", device_preference="cpu")
    res = adapter.generate_image(
        ImageGenerationRequest(
            shot_id="shot_001",
            prompt="Aunt Sara opens the cedar photo chest",
            style_reference_image=tmp_path / "style.png",
            character_reference_images=(tmp_path / "sara.png",),
            output_path=tmp_path / "out.png",
        )
    )
    assert res.conditioning_applied is False
    assert res.conditioning_mode == "text_prompt_only"
    # Default conditioning mode is "none" (disabled): reference images are resolved
    # but not conditioned. The adapter reports this honestly rather than claiming
    # Reference-AdaIN was applied.
    assert "image_conditioning_disabled" in res.limitations


def test_cli_reference_sheet_and_character_selective_regeneration(tmp_path: Path) -> None:
    sb = _two_character_storyboard()
    sb_path = tmp_path / "sb.json"
    sb_path.write_text(json.dumps(sb.model_dump(mode="json")), encoding="utf-8")

    env = {
        "HERITAGE_SHORT_RUNTIME_DIR": str(tmp_path / "pipeline-data"),
        "HERITAGE_SHORT_RUNS_JSONL": str(tmp_path / "runs.jsonl"),
        "HERITAGE_SHORT_SCHEMA_PATH": str(Path("schema/storyboard.schema.json").resolve()),
        "HERITAGE_SHORT_IMAGE_PROVIDER": "mock",
    }
    runner = CliRunner()

    # 1. Generate reference sheets only
    res_refs = runner.invoke(
        app,
        ["generate-keyframes", str(sb_path), "--stage", "prepare_reference_sheet"],
        env=env,
    )
    assert res_refs.exit_code == 0, res_refs.stderr
    payload_refs = json.loads(res_refs.stdout)
    assert payload_refs["status"] == "succeeded"
    assert set(payload_refs["generated_references"].keys()) == {
        "style:global",
        "character:sara",
        "character:dawit",
    }
    assert payload_refs["generated_images"] == {}

    # 2. Generate all keyframes (reuses cached reference sheets!)
    res_kf = runner.invoke(app, ["generate-keyframes", str(sb_path)], env=env)
    assert res_kf.exit_code == 0, res_kf.stderr
    payload_kf = json.loads(res_kf.stdout)
    assert payload_kf["cached_count"] == 4  # validate + style + sara + dawit
    assert payload_kf["succeeded_count"] == 3

    # 3. Dry-run plan for forcing --character sara
    res_plan = runner.invoke(
        app,
        ["plan", str(sb_path), "--character", "sara", "--force"],
        env=env,
    )
    assert res_plan.exit_code == 0, res_plan.stderr
    payload_plan = json.loads(res_plan.stdout)
    assert payload_plan["provider_calls"] == 0
    assert payload_plan["forced_count"] >= 2

    # 4. Force regenerate --character sara -> only sara reference + shot_001 affected
    res_force = runner.invoke(
        app,
        ["generate-keyframes", str(sb_path), "--character", "sara", "--force"],
        env=env,
    )
    assert res_force.exit_code == 0, res_force.stderr
    payload_force = json.loads(res_force.stdout)
    assert payload_force["succeeded_count"] == 2  # character.sara + shot_001
    assert payload_force["cached_count"] == 2  # validate + global style


def test_dry_run_explains_character_and_style_reference_decisions(tmp_path: Path) -> None:
    sb = _two_character_storyboard()
    dag_builder = WorkflowDagBuilder(cache_root=tmp_path / "cache" / "tasks", asset_root=tmp_path)
    executor = WorkflowExecutor(dag_builder=dag_builder)

    dry = executor.build_dry_run(
        sb,
        WorkflowDryRunRequest(target_stages=("prepare_reference_sheet",)),
    )
    by_id = {d.task_id: d for d in dry.decisions}
    assert by_id[STYLE_REFERENCE_TASK_ID].inclusion == "target"
    assert by_id[character_reference_task_id("sara")].inclusion == "target"
    assert by_id["shot.shot_001.generate_keyframe"].inclusion == "excluded"
