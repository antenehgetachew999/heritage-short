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

    output_file.write_bytes(b"second")
    second_path = cache_store.write_manifest(
        task=task,
        fingerprint=fp_result.fingerprint,
        fingerprint_input=fp_result.fingerprint_input,
        input_summary={"task": task.task_id, "attempt": 2},
        output_paths=[output_file],
    )

    assert first_path == second_path
    assert second_path.read_text(encoding="utf-8") == first_manifest
