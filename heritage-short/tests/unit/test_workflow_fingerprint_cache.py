from __future__ import annotations

import json
from pathlib import Path

from heritage_short.application.ports.workflow_engine import WorkflowTask
from heritage_short.domain.models import Storyboard
from heritage_short.workflow.cache import WorkflowCacheStore
from heritage_short.workflow.fingerprint import WorkflowFingerprintBuilder


def _load_storyboard(path: str) -> Storyboard:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return Storyboard.model_validate(data)


def _task(
    task_id: str,
    stage: str,
    shot_id: str | None,
    dependencies: tuple[str, ...],
) -> WorkflowTask:
    return WorkflowTask(task_id=task_id, stage=stage, shot_id=shot_id, dependencies=dependencies)


def test_fingerprint_identical_inputs_are_stable() -> None:
    storyboard = _load_storyboard("tests/fixtures/storyboard_valid.json")
    task = _task("shot.shot_001.generate_keyframe", "generate_keyframe", "shot_001", tuple())
    builder = WorkflowFingerprintBuilder(task_version="v1")

    first = builder.build(storyboard=storyboard, task=task, upstream_artifact_hashes={})
    second = builder.build(storyboard=storyboard, task=task, upstream_artifact_hashes={})

    assert first.fingerprint == second.fingerprint


def test_fingerprint_changes_when_relevant_inputs_change() -> None:
    storyboard = _load_storyboard("tests/fixtures/storyboard_valid.json")
    changed_payload = storyboard.model_dump(mode="json")
    changed_payload["shots"][0]["image_prompt"] = "different visual concept"
    changed_storyboard = Storyboard.model_validate(changed_payload)

    task = _task("shot.shot_001.generate_keyframe", "generate_keyframe", "shot_001", tuple())
    builder = WorkflowFingerprintBuilder(task_version="v1")

    original = builder.build(storyboard=storyboard, task=task, upstream_artifact_hashes={})
    changed = builder.build(storyboard=changed_storyboard, task=task, upstream_artifact_hashes={})

    assert original.fingerprint != changed.fingerprint


def test_fingerprint_ignores_unrelated_storyboard_fields_for_keyframe_task() -> None:
    storyboard = _load_storyboard("tests/fixtures/storyboard_valid.json")
    changed_payload = storyboard.model_dump(mode="json")
    changed_payload["shots"][0]["narrative_purpose"] = "changed narrative note only"
    changed_storyboard = Storyboard.model_validate(changed_payload)

    task = _task("shot.shot_001.generate_keyframe", "generate_keyframe", "shot_001", tuple())
    builder = WorkflowFingerprintBuilder(task_version="v1")

    original = builder.build(storyboard=storyboard, task=task, upstream_artifact_hashes={})
    changed = builder.build(storyboard=changed_storyboard, task=task, upstream_artifact_hashes={})

    assert original.fingerprint == changed.fingerprint


def test_changed_upstream_hashes_change_downstream_fingerprint() -> None:
    storyboard = _load_storyboard("tests/fixtures/storyboard_valid.json")
    task = _task(
        "shot.shot_001.generate_motion_video",
        "generate_motion_video",
        "shot_001",
        ("shot.shot_001.generate_keyframe",),
    )
    builder = WorkflowFingerprintBuilder(task_version="v1")

    first = builder.build(
        storyboard=storyboard,
        task=task,
        upstream_artifact_hashes={"shot.shot_001.generate_keyframe": "hash_one"},
    )
    second = builder.build(
        storyboard=storyboard,
        task=task,
        upstream_artifact_hashes={"shot.shot_001.generate_keyframe": "hash_two"},
    )

    assert first.fingerprint != second.fingerprint


def test_fingerprint_is_stable_when_dictionary_order_changes() -> None:
    storyboard = _load_storyboard("tests/fixtures/storyboard_valid.json")
    task = _task(
        "global.assemble_final",
        "assemble_final",
        None,
        (
            "global.select_music_candidate",
            "shot.shot_001.generate_motion_video",
        ),
    )
    builder = WorkflowFingerprintBuilder(task_version="v1")

    first = builder.build(
        storyboard=storyboard,
        task=task,
        upstream_artifact_hashes={
            "global.select_music_candidate": "hash_music",
            "shot.shot_001.generate_motion_video": "hash_video",
        },
    )
    second = builder.build(
        storyboard=storyboard,
        task=task,
        upstream_artifact_hashes={
            "shot.shot_001.generate_motion_video": "hash_video",
            "global.select_music_candidate": "hash_music",
        },
    )

    assert first.fingerprint == second.fingerprint


def test_cache_rejects_missing_or_corrupted_outputs(tmp_path: Path) -> None:
    cache_store = WorkflowCacheStore(cache_root=tmp_path / "cache" / "tasks")
    output_file = tmp_path / "artifact.bin"
    output_file.write_bytes(b"ok")

    storyboard = _load_storyboard("tests/fixtures/storyboard_valid.json")
    task = _task("shot.shot_001.generate_keyframe", "generate_keyframe", "shot_001", tuple())
    fp_builder = WorkflowFingerprintBuilder(task_version="v1")
    fp_result = fp_builder.build(storyboard=storyboard, task=task, upstream_artifact_hashes={})

    cache_store.write_manifest(
        task=task,
        fingerprint=fp_result.fingerprint,
        fingerprint_input=fp_result.fingerprint_input,
        input_summary={"task": task.task_id},
        output_paths=[output_file],
    )

    assert (
        cache_store.evaluate_fingerprint(task.task_id, fp_result.fingerprint).cache_status
        == "hit"
    )

    output_file.unlink()
    missing_result = cache_store.evaluate_fingerprint(task.task_id, fp_result.fingerprint)
    assert missing_result.cache_status == "miss"
    assert missing_result.reason == "invalid_output_missing"


def test_incomplete_cache_manifest_is_not_accepted(tmp_path: Path) -> None:
    cache_store = WorkflowCacheStore(cache_root=tmp_path / "cache" / "tasks")
    task_id = "shot.shot_001.generate_keyframe"
    fingerprint = "abc123"
    manifest_dir = cache_store.fingerprint_cache_dir(task_id, fingerprint)
    manifest_dir.mkdir(parents=True, exist_ok=True)
    (manifest_dir / "manifest.json").write_text("{\"incomplete\": true}", encoding="utf-8")

    result = cache_store.evaluate_fingerprint(task_id, fingerprint)
    assert result.cache_status == "miss"
    assert result.reason == "invalid_cache_manifest"


def test_changed_upstream_artifact_is_reported_for_downstream_task(tmp_path: Path) -> None:
    cache_store = WorkflowCacheStore(cache_root=tmp_path / "cache" / "tasks")
    storyboard = _load_storyboard("tests/fixtures/storyboard_valid.json")
    task = _task(
        "shot.shot_001.generate_motion_video",
        "generate_motion_video",
        "shot_001",
        ("shot.shot_001.generate_keyframe",),
    )
    fp_builder = WorkflowFingerprintBuilder(task_version="v1")

    old_fp = fp_builder.build(
        storyboard=storyboard,
        task=task,
        upstream_artifact_hashes={"shot.shot_001.generate_keyframe": "keyframe_hash_old"},
    )
    output_file = tmp_path / "video.mp4"
    output_file.write_bytes(b"video")
    cache_store.write_manifest(
        task=task,
        fingerprint=old_fp.fingerprint,
        fingerprint_input=old_fp.fingerprint_input,
        input_summary={"task": task.task_id},
        output_paths=[output_file],
    )

    new_fp = fp_builder.build(
        storyboard=storyboard,
        task=task,
        upstream_artifact_hashes={"shot.shot_001.generate_keyframe": "keyframe_hash_new"},
    )
    reason = cache_store.summarize_miss_reason(
        task=task,
        candidate_input=new_fp.fingerprint_input,
        upstream_dependency_changed=True,
    )
    assert reason == "changed_upstream_artifact"


def test_task_id_cache_path_is_filesystem_safe(tmp_path: Path) -> None:
    cache_store = WorkflowCacheStore(cache_root=tmp_path / "cache" / "tasks")
    raw_task_id = "shot.shot/001.generate_keyframe"
    task_dir = cache_store.task_cache_dir(raw_task_id)
    assert task_dir.name == "shot.shot%2F001.generate_keyframe"


def test_existing_valid_manifest_is_not_overwritten(tmp_path: Path) -> None:
    cache_store = WorkflowCacheStore(cache_root=tmp_path / "cache" / "tasks")
    storyboard = _load_storyboard("tests/fixtures/storyboard_valid.json")
    task = _task("shot.shot_001.generate_keyframe", "generate_keyframe", "shot_001", tuple())
    fp_builder = WorkflowFingerprintBuilder(task_version="v1")
    fp_result = fp_builder.build(storyboard=storyboard, task=task, upstream_artifact_hashes={})

    output_file = tmp_path / "artifact.bin"
    output_file.write_bytes(b"first")
    first_path = cache_store.write_manifest(
        task=task,
        fingerprint=fp_result.fingerprint,
        fingerprint_input=fp_result.fingerprint_input,
        input_summary={"task": task.task_id, "attempt": 1},
        output_paths=[output_file],
    )
    first_manifest = first_path.read_text(encoding="utf-8")

    output_file_two = tmp_path / "artifact_two.bin"
    output_file_two.write_bytes(b"second")
    second_path = cache_store.write_manifest(
        task=task,
        fingerprint=fp_result.fingerprint,
        fingerprint_input=fp_result.fingerprint_input,
        input_summary={"task": task.task_id, "attempt": 2},
        output_paths=[output_file_two],
    )

    assert first_path == second_path
    assert second_path.read_text(encoding="utf-8") == first_manifest


def test_cache_replaces_invalid_manifest_when_output_corrupted_or_missing(tmp_path: Path) -> None:
    cache_store = WorkflowCacheStore(cache_root=tmp_path / "cache" / "tasks")
    storyboard = _load_storyboard("tests/fixtures/storyboard_valid.json")
    task = _task("shot.shot_001.generate_keyframe", "generate_keyframe", "shot_001", tuple())
    fp_builder = WorkflowFingerprintBuilder(task_version="v1")
    fp_result = fp_builder.build(storyboard=storyboard, task=task, upstream_artifact_hashes={})

    output_file = tmp_path / "artifact.bin"
    output_file.write_bytes(b"first")
    manifest_path = cache_store.write_manifest(
        task=task,
        fingerprint=fp_result.fingerprint,
        fingerprint_input=fp_result.fingerprint_input,
        input_summary={"task": task.task_id, "attempt": 1},
        output_paths=[output_file],
    )
    initial_eval = cache_store.evaluate_fingerprint(task.task_id, fp_result.fingerprint)
    assert initial_eval.cache_status == "hit"

    output_file.write_bytes(b"corrupted")
    corrupt_eval = cache_store.evaluate_fingerprint(task.task_id, fp_result.fingerprint)
    assert corrupt_eval.cache_status == "miss"
    assert corrupt_eval.reason == "invalid_output_hash_mismatch"

    repaired_file = tmp_path / "artifact_repaired.bin"
    repaired_file.write_bytes(b"repaired")
    repaired_manifest_path = cache_store.write_manifest(
        task=task,
        fingerprint=fp_result.fingerprint,
        fingerprint_input=fp_result.fingerprint_input,
        input_summary={"task": task.task_id, "attempt": 2},
        output_paths=[repaired_file],
    )
    assert repaired_manifest_path == manifest_path
    repaired_eval = cache_store.evaluate_fingerprint(task.task_id, fp_result.fingerprint)
    assert repaired_eval.cache_status == "hit"
    assert repaired_eval.manifest is not None
    assert repaired_eval.manifest.output_artifacts[0].path == str(repaired_file)


def test_cache_rejects_tampered_output_bundle_hash(tmp_path: Path) -> None:
    cache_store = WorkflowCacheStore(cache_root=tmp_path / "cache" / "tasks")
    storyboard = _load_storyboard("tests/fixtures/storyboard_valid.json")
    task = _task("shot.shot_001.generate_keyframe", "generate_keyframe", "shot_001", tuple())
    fp_builder = WorkflowFingerprintBuilder(task_version="v1")
    fp_result = fp_builder.build(storyboard=storyboard, task=task, upstream_artifact_hashes={})

    output_file = tmp_path / "artifact.bin"
    output_file.write_bytes(b"valid")
    manifest_path = cache_store.write_manifest(
        task=task,
        fingerprint=fp_result.fingerprint,
        fingerprint_input=fp_result.fingerprint_input,
        input_summary={"task": task.task_id},
        output_paths=[output_file],
    )

    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["output_bundle_hash"] = "0" * 64
    manifest_path.write_text(json.dumps(payload), encoding="utf-8")

    decision = cache_store.evaluate_fingerprint(task.task_id, fp_result.fingerprint)
    assert decision.cache_status == "miss"
    assert decision.reason == "invalid_output_bundle_hash_mismatch"


def test_reference_asset_content_hash_invalidates_reference_and_keyframes_only(
    tmp_path: Path,
) -> None:
    asset_file = tmp_path / "refs" / "grandfather.png"
    asset_file.parent.mkdir(parents=True, exist_ok=True)
    asset_file.write_bytes(b"version-1")

    storyboard = _load_storyboard("tests/fixtures/storyboard_valid.json")
    payload = storyboard.model_dump(mode="json")
    payload["characters"][0]["reference_asset"] = "refs/grandfather.png"
    payload["shots"][0]["overrides"] = {"character_ids": ["char_1"]}
    sb = Storyboard.model_validate(payload)

    builder = WorkflowFingerprintBuilder(task_version="v1", asset_root=tmp_path)
    ref_task = _task(
        "character.char_1.prepare_reference_sheet",
        "prepare_reference_sheet",
        None,
        ("global.validate_storyboard",),
    )
    kf_task = _task(
        "shot.shot_001.generate_keyframe",
        "generate_keyframe",
        "shot_001",
        ("global.prepare_reference_sheet", "character.char_1.prepare_reference_sheet"),
    )
    narration_task = _task(
        "shot.shot_001.generate_narration",
        "generate_narration",
        "shot_001",
        ("global.validate_storyboard",),
    )

    ref_1 = builder.build(storyboard=sb, task=ref_task, upstream_artifact_hashes={})
    kf_1 = builder.build(storyboard=sb, task=kf_task, upstream_artifact_hashes={})
    nar_1 = builder.build(storyboard=sb, task=narration_task, upstream_artifact_hashes={})

    # Same path, modified file contents -> reference sheet and keyframe change; narration unchanged.
    asset_file.write_bytes(b"version-2")
    ref_2 = builder.build(storyboard=sb, task=ref_task, upstream_artifact_hashes={})
    kf_2 = builder.build(storyboard=sb, task=kf_task, upstream_artifact_hashes={})
    nar_2 = builder.build(storyboard=sb, task=narration_task, upstream_artifact_hashes={})

    assert ref_1.fingerprint != ref_2.fingerprint
    assert kf_1.fingerprint != kf_2.fingerprint
    assert nar_1.fingerprint == nar_2.fingerprint


def test_fingerprint_scoping_for_aspect_ratio_pronunciation_music_cue_and_draft_mode() -> None:
    storyboard = _load_storyboard("tests/fixtures/storyboard_valid.json")
    builder = WorkflowFingerprintBuilder(
        task_version="v1",
        stage_provider_configs={"generate_narration": {"provider": "mock", "model": "mock-v1"}},
    )

    motion_task = _task(
        "shot.shot_001.generate_motion_video",
        "generate_motion_video",
        "shot_001",
        ("shot.shot_001.generate_keyframe",),
    )
    assembly_task = _task("global.assemble_final", "assemble_final", None, ())
    narration_task = _task("shot.shot_001.generate_narration", "generate_narration", "shot_001", ())
    music_task = _task("global.generate_music_candidates", "generate_music_candidates", None, ())
    validate_task = _task("global.validate_storyboard", "validate_storyboard", None, ())

    # Output aspect ratio change affects assembly only, not motion video.
    ar_payload = storyboard.model_dump(mode="json")
    ar_payload["outputs"]["formats"] = [
        {"name": "vertical", "aspect_ratio": "9:16", "resolution": "1080x1920"}
    ]
    ar_sb = Storyboard.model_validate(ar_payload)
    assert (
        builder.build(storyboard, motion_task, {}).fingerprint
        == builder.build(ar_sb, motion_task, {}).fingerprint
    )
    assert (
        builder.build(storyboard, assembly_task, {}).fingerprint
        != builder.build(ar_sb, assembly_task, {}).fingerprint
    )

    # Pronunciation notes affect narration only.
    pron_payload = storyboard.model_dump(mode="json")
    pron_payload["narration"]["pronunciation_notes"] = "Emphasize family name"
    pron_sb = Storyboard.model_validate(pron_payload)
    assert (
        builder.build(storyboard, narration_task, {}).fingerprint
        != builder.build(pron_sb, narration_task, {}).fingerprint
    )
    assert (
        builder.build(storyboard, motion_task, {}).fingerprint
        == builder.build(pron_sb, motion_task, {}).fingerprint
    )

    # Shot music_cue affects music generation only.
    cue_payload = storyboard.model_dump(mode="json")
    cue_payload["shots"][0]["music_cue"] = "solo cello swell"
    cue_sb = Storyboard.model_validate(cue_payload)
    assert (
        builder.build(storyboard, music_task, {}).fingerprint
        != builder.build(cue_sb, music_task, {}).fingerprint
    )
    assert (
        builder.build(storyboard, narration_task, {}).fingerprint
        == builder.build(cue_sb, narration_task, {}).fingerprint
    )

    # draft_mode affects generative stages, not validate_storyboard.
    draft_payload = storyboard.model_dump(mode="json")
    draft_payload["generation"]["draft_mode"] = False
    draft_sb = Storyboard.model_validate(draft_payload)
    assert (
        builder.build(storyboard, motion_task, {}).fingerprint
        != builder.build(draft_sb, motion_task, {}).fingerprint
    )
    assert (
        builder.build(storyboard, validate_task, {}).fingerprint
        == builder.build(draft_sb, validate_task, {}).fingerprint
    )
