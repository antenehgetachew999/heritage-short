from __future__ import annotations

import json
import threading
import time
from collections import Counter
from pathlib import Path

import pytest
from _pytest.monkeypatch import MonkeyPatch

from heritage_short.application.ports.workflow_engine import (
    PermanentTaskError,
    TransientTaskError,
    WorkflowExecutionRequest,
    WorkflowExecutionResult,
    WorkflowTask,
    WorkflowTaskContext,
    WorkflowTaskHandler,
    WorkflowTaskOutput,
    WorkflowTaskStateEvent,
)
from heritage_short.domain.models import Storyboard
from heritage_short.workflow.dag_builder import WorkflowDagBuilder
from heritage_short.workflow.executor import WorkflowExecutor
from heritage_short.workflow.retry import RetryPolicy


def _load_storyboard(path: str = "tests/fixtures/storyboard_valid.json") -> Storyboard:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return Storyboard.model_validate(data)


def _make_executor(
    tmp_path: Path,
    *,
    retry_policy: RetryPolicy | None = None,
    sleep_fn: list[float] | None = None,
) -> WorkflowExecutor:
    dag_builder = WorkflowDagBuilder(cache_root=tmp_path / "cache" / "tasks")
    sleeper = sleep_fn.append if sleep_fn is not None else (lambda _sec: None)
    return WorkflowExecutor(
        dag_builder=dag_builder,
        artifacts_root=tmp_path / "cache" / "artifacts",
        staging_root=tmp_path / "tmp" / "workflow",
        retry_policy=retry_policy
        or RetryPolicy(max_attempts=3, base_delay_sec=0.1, jitter_ratio=0.0),
        sleep_fn=sleeper,
        random_fn=lambda: 0.0,
    )


def _default_handlers(
    recorder: list[str] | None = None,
    lock: threading.Lock | None = None,
) -> dict[str, WorkflowTaskHandler]:
    def _handler(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        if recorder is not None:
            if lock is not None:
                with lock:
                    recorder.append(context.task.task_id)
            else:
                recorder.append(context.task.task_id)
        out = context.staging_dir / f"{context.task.stage}.json"
        out.write_text(
            json.dumps(
                {
                    "task_id": context.task.task_id,
                    "fingerprint": context.fingerprint,
                    "upstream_hashes": dict(context.upstream_hashes),
                    "upstream_files": {
                        dep: [str(p) for p in paths]
                        for dep, paths in context.upstream_artifacts.items()
                    },
                },
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        return WorkflowTaskOutput(output_paths=(out,))

    stages = (
        "validate_storyboard",
        "prepare_reference_sheet",
        "generate_music_candidates",
        "select_music_candidate",
        "generate_keyframe",
        "generate_motion_video",
        "generate_narration",
        "build_subtitle_timing",
        "assemble_final",
    )
    return {stage: _handler for stage in stages}


def test_executor_respects_dependency_ordering_and_states(tmp_path: Path) -> None:
    executor = _make_executor(tmp_path)
    storyboard = _load_storyboard()
    events: list[WorkflowTaskStateEvent] = []
    execution_order: list[str] = []
    lock = threading.Lock()

    result = executor.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=_default_handlers(execution_order, lock),
            run_id="run_order",
            on_task_state_change=events.append,
        )
    )

    assert result.status == "succeeded"
    assert result.succeeded_count == len(result.task_results)
    assert result.failed_count == 0
    assert result.skipped_count == 0

    pos = {task_id: idx for idx, task_id in enumerate(execution_order)}
    dag = executor.build_plan(storyboard)
    for task in dag.tasks:
        for dep in task.dependencies:
            assert pos[dep] < pos[task.task_id]

    assert [rec.task_id for rec in result.task_results] == [task.task_id for task in dag.tasks]
    statuses_for_validate = [e.status for e in events if e.task_id == "global.validate_storyboard"]
    assert statuses_for_validate == ["pending", "running", "succeeded"]


def test_executor_runs_independent_tasks_concurrently_and_enforces_limit(tmp_path: Path) -> None:
    executor = _make_executor(tmp_path)
    storyboard = _load_storyboard()

    lock = threading.Lock()
    active = 0
    peak_active = 0
    entered_parallel = threading.Event()
    parallel_count = 0

    handlers = _default_handlers()

    def _keyframe_handler(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        nonlocal active, peak_active, parallel_count
        with lock:
            active += 1
            peak_active = max(peak_active, active)
            parallel_count += 1
            if parallel_count >= 2:
                entered_parallel.set()
        entered_parallel.wait(timeout=1.0)
        time.sleep(0.03)
        try:
            out = context.staging_dir / "frame.png"
            out.write_bytes(f"frame-{context.task.shot_id}".encode())
            return WorkflowTaskOutput(output_paths=(out,))
        finally:
            with lock:
                active -= 1

    def _monitored_stage(stage: str) -> WorkflowTaskHandler:
        base = handlers[stage]

        def _wrapped(context: WorkflowTaskContext) -> WorkflowTaskOutput:
            nonlocal active, peak_active
            with lock:
                active += 1
                peak_active = max(peak_active, active)
            time.sleep(0.02)
            try:
                return base(context)
            finally:
                with lock:
                    active -= 1

        return _wrapped

    monitored = {stage: _monitored_stage(stage) for stage in handlers}
    monitored["generate_keyframe"] = _keyframe_handler

    result = executor.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=monitored,
            max_concurrency=2,
        )
    )

    assert result.status == "succeeded"
    assert entered_parallel.is_set()
    assert peak_active == 2


def test_executor_cache_hit_reuses_outputs_without_invoking_handlers(tmp_path: Path) -> None:
    executor = _make_executor(tmp_path)
    storyboard = _load_storyboard()

    first_calls: list[str] = []
    first = executor.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=_default_handlers(first_calls, threading.Lock()),
            run_id="run_1",
        )
    )
    assert first.status == "succeeded"
    assert len(first_calls) == 14

    second_calls: list[str] = []
    events: list[WorkflowTaskStateEvent] = []
    second = executor.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=_default_handlers(second_calls, threading.Lock()),
            run_id="run_2",
            on_task_state_change=events.append,
        )
    )

    assert second.status == "succeeded"
    assert second_calls == []
    assert second.cached_count == 14
    assert second.succeeded_count == 0
    for rec in second.task_results:
        assert rec.status == "cached"
        assert rec.cache_hit is True
        assert rec.attempts == 0
        assert all(path.exists() for path in rec.output_paths)
    assert [
        e.status for e in events if e.task_id == "global.assemble_final"
    ] == ["pending", "cached"]


def test_executor_propagates_actual_upstream_bundle_hashes(tmp_path: Path) -> None:
    executor = _make_executor(tmp_path)
    storyboard = _load_storyboard()
    handlers = _default_handlers()

    first = executor.execute(
        WorkflowExecutionRequest(storyboard=storyboard, task_handlers=handlers, run_id="run_a")
    )
    assert first.status == "succeeded"

    validate_rec = first.get_task("global.validate_storyboard")
    keyframe_rec = first.get_task("shot.shot_001.generate_keyframe")
    video_rec = first.get_task("shot.shot_001.generate_motion_video")
    assert validate_rec is not None and validate_rec.output_bundle_hash is not None
    assert keyframe_rec is not None and keyframe_rec.output_bundle_hash is not None
    assert video_rec is not None and video_rec.output_bundle_hash is not None

    video_payload = json.loads(video_rec.output_paths[0].read_text(encoding="utf-8"))
    assert video_payload["upstream_hashes"] == {
        "shot.shot_001.generate_keyframe": keyframe_rec.output_bundle_hash
    }

    # Change shot_001 image prompt -> keyframe + video + assemble_final miss; shot_002 stays cached.
    modified_payload = storyboard.model_dump(mode="json")
    modified_payload["shots"][0]["image_prompt"] = "updated sunrise workshop lighting"
    modified_storyboard = Storyboard.model_validate(modified_payload)

    dry_run = executor.build_dry_run(modified_storyboard)
    dry_by_id = {d.task_id: d for d in dry_run.decisions}
    assert dry_by_id["shot.shot_001.generate_keyframe"].cache_status == "miss"
    assert dry_by_id["shot.shot_001.generate_motion_video"].reason == "changed_upstream_artifact"
    assert dry_by_id["shot.shot_002.generate_keyframe"].cache_status == "hit"

    second_calls: list[str] = []
    second = executor.execute(
        WorkflowExecutionRequest(
            storyboard=modified_storyboard,
            task_handlers=_default_handlers(second_calls, threading.Lock()),
            run_id="run_b",
        )
    )
    assert second.status == "succeeded"
    assert set(second_calls) == {
        "shot.shot_001.generate_keyframe",
        "shot.shot_001.generate_motion_video",
        "global.assemble_final",
    }
    second_video = second.get_task("shot.shot_001.generate_motion_video")
    assert second_video is not None
    assert second_video.fingerprint != video_rec.fingerprint


def test_executor_retries_transient_error_and_succeeds(tmp_path: Path) -> None:
    sleeps: list[float] = []
    executor = _make_executor(
        tmp_path,
        retry_policy=RetryPolicy(max_attempts=3, base_delay_sec=0.25, jitter_ratio=0.0),
        sleep_fn=sleeps,
    )
    storyboard = _load_storyboard()
    handlers = _default_handlers()
    attempts_seen: list[int] = []

    def _flaky_keyframe(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        if context.task.shot_id == "shot_001":
            attempts_seen.append(context.attempt)
            if context.attempt < 3:
                raise TransientTaskError("temporary GPU busy", retry_after_sec=0.5)
        out = context.staging_dir / "keyframe.png"
        out.write_bytes(b"img")
        return WorkflowTaskOutput(output_paths=(out,))

    handlers["generate_keyframe"] = _flaky_keyframe

    result = executor.execute(
        WorkflowExecutionRequest(storyboard=storyboard, task_handlers=handlers, run_id="run_retry")
    )

    assert result.status == "succeeded"
    assert attempts_seen == [1, 2, 3]
    assert sleeps == [0.5, 0.5]
    rec = result.get_task("shot.shot_001.generate_keyframe")
    assert rec is not None
    assert rec.status == "succeeded"
    assert rec.attempts == 3


def test_executor_emits_per_attempt_running_events_and_skips_running_when_handler_missing(
    tmp_path: Path,
) -> None:
    executor = _make_executor(
        tmp_path,
        retry_policy=RetryPolicy(max_attempts=3, base_delay_sec=0.0, jitter_ratio=0.0),
    )
    storyboard = _load_storyboard()
    events_retry: list[WorkflowTaskStateEvent] = []
    handlers_retry = _default_handlers()

    def _flaky(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        if context.task.shot_id == "shot_001" and context.attempt < 3:
            raise TransientTaskError("retry me")
        out = context.staging_dir / "kf.png"
        out.write_bytes(b"ok")
        return WorkflowTaskOutput(output_paths=(out,))

    handlers_retry["generate_keyframe"] = _flaky
    res_retry = executor.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=handlers_retry,
            run_id="run_events_retry",
            on_task_state_change=events_retry.append,
        )
    )
    assert res_retry.status == "succeeded"
    shot1_events = [
        (e.status, e.attempt)
        for e in events_retry
        if e.task_id == "shot.shot_001.generate_keyframe"
    ]
    assert shot1_events == [
        ("pending", 0),
        ("running", 1),
        ("running", 2),
        ("running", 3),
        ("succeeded", 3),
    ]

    # Missing handler must NOT emit a running event and must report attempts=0.
    executor_missing = _make_executor(tmp_path / "missing_handler")
    events_missing: list[WorkflowTaskStateEvent] = []
    handlers_missing = _default_handlers()
    del handlers_missing["generate_keyframe"]
    res_missing = executor_missing.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=handlers_missing,
            run_id="run_events_missing",
            on_task_state_change=events_missing.append,
        )
    )
    assert res_missing.status == "failed"
    missing_rec = res_missing.get_task("shot.shot_001.generate_keyframe")
    assert missing_rec is not None
    assert missing_rec.status == "failed"
    assert missing_rec.attempts == 0
    assert missing_rec.error_category == "permanent"
    missing_events = [
        (e.status, e.attempt)
        for e in events_missing
        if e.task_id == "shot.shot_001.generate_keyframe"
    ]
    assert missing_events == [("pending", 0), ("failed", 0)]


def test_executor_failure_isolation_and_propagation_without_polluting_cache(tmp_path: Path) -> None:
    sleeps: list[float] = []
    executor = _make_executor(
        tmp_path,
        retry_policy=RetryPolicy(max_attempts=3, base_delay_sec=0.2, jitter_ratio=0.0),
        sleep_fn=sleeps,
    )
    storyboard = _load_storyboard()
    handlers = _default_handlers()
    shot1_attempts = 0

    def _failing_keyframe(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        nonlocal shot1_attempts
        if context.task.shot_id == "shot_001":
            shot1_attempts += 1
            partial = context.staging_dir / "partial.png"
            partial.write_bytes(b"incomplete")
            raise PermanentTaskError("invalid prompt token")
        out = context.staging_dir / "keyframe.png"
        out.write_bytes(b"valid-shot-2")
        return WorkflowTaskOutput(output_paths=(out,))

    handlers["generate_keyframe"] = _failing_keyframe

    result = executor.execute(
        WorkflowExecutionRequest(storyboard=storyboard, task_handlers=handlers, run_id="run_fail")
    )

    assert result.status == "failed"
    assert shot1_attempts == 1
    assert sleeps == []

    failed = result.get_task("shot.shot_001.generate_keyframe")
    dependent_video = result.get_task("shot.shot_001.generate_motion_video")
    dependent_assembly = result.get_task("global.assemble_final")
    independent_shot2_video = result.get_task("shot.shot_002.generate_motion_video")
    independent_music = result.get_task("global.select_music_candidate")

    assert failed is not None and failed.status == "failed"
    assert failed.error_category == "permanent"
    assert failed.attempts == 1
    assert dependent_video is not None and dependent_video.status == "skipped"
    assert dependent_assembly is not None and dependent_assembly.status == "skipped"
    assert independent_shot2_video is not None and independent_shot2_video.status == "succeeded"
    assert independent_music is not None and independent_music.status == "succeeded"

    # Failed task must not have any cache manifest; independent completed tasks MUST be cached.
    cache_store = executor.dag_builder.cache_store
    assert cache_store.latest_valid_manifest("shot.shot_001.generate_keyframe") is None
    assert cache_store.latest_valid_manifest("shot.shot_002.generate_motion_video") is not None

    # Staging directory must be cleaned up.
    staging_task_dir = (
        tmp_path / "tmp" / "workflow" / "run_fail" / "shot.shot_001.generate_keyframe"
    )
    assert not staging_task_dir.exists()


def test_executor_rejects_invalid_handler_outputs_without_publishing(tmp_path: Path) -> None:
    executor = _make_executor(tmp_path)
    storyboard = _load_storyboard()
    handlers = _default_handlers()

    external_file = tmp_path / "outside.png"
    external_file.write_bytes(b"outside")

    def _bad_output_handler(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        if context.task.shot_id == "shot_001":
            return WorkflowTaskOutput(output_paths=(external_file,))
        out = context.staging_dir / "ok.png"
        out.write_bytes(b"ok")
        return WorkflowTaskOutput(output_paths=(out,))

    handlers["generate_keyframe"] = _bad_output_handler

    result = executor.execute(
        WorkflowExecutionRequest(storyboard=storyboard, task_handlers=handlers)
    )
    assert result.status == "failed"
    failed = result.get_task("shot.shot_001.generate_keyframe")
    assert failed is not None
    assert failed.status == "failed"
    assert failed.error_category == "permanent"
    assert (
        executor.dag_builder.cache_store.latest_valid_manifest("shot.shot_001.generate_keyframe")
        is None
    )


def test_executor_preserves_existing_valid_cache_entry(tmp_path: Path) -> None:
    executor = _make_executor(tmp_path)
    storyboard = _load_storyboard()
    handlers = _default_handlers()

    first = executor.execute(
        WorkflowExecutionRequest(storyboard=storyboard, task_handlers=handlers, run_id="run_1")
    )
    keyframe_rec = first.get_task("shot.shot_001.generate_keyframe")
    assert keyframe_rec is not None
    cached_file = keyframe_rec.output_paths[0]
    original_bytes = cached_file.read_bytes()

    # Second run sees valid cache entry and preserves file & manifest verbatim.
    second = executor.execute(
        WorkflowExecutionRequest(storyboard=storyboard, task_handlers=handlers, run_id="run_2")
    )
    second_rec = second.get_task("shot.shot_001.generate_keyframe")
    assert second_rec is not None
    assert second_rec.status == "cached"
    assert second_rec.output_paths[0].read_bytes() == original_bytes


def test_executor_exhausts_max_retries_and_skips_dependents(tmp_path: Path) -> None:
    sleeps: list[float] = []
    executor = _make_executor(
        tmp_path,
        retry_policy=RetryPolicy(max_attempts=3, base_delay_sec=0.1, jitter_ratio=0.0),
        sleep_fn=sleeps,
    )
    storyboard = _load_storyboard()
    handlers = _default_handlers()
    attempts_seen: list[int] = []

    def _always_transient(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        if context.task.shot_id == "shot_001":
            attempts_seen.append(context.attempt)
            raise TransientTaskError("provider timeout")
        out = context.staging_dir / "keyframe.png"
        out.write_bytes(b"ok")
        return WorkflowTaskOutput(output_paths=(out,))

    handlers["generate_keyframe"] = _always_transient

    result = executor.execute(
        WorkflowExecutionRequest(storyboard=storyboard, task_handlers=handlers, run_id="run_max")
    )

    assert result.status == "failed"
    assert attempts_seen == [1, 2, 3]
    assert sleeps == [0.1, 0.2]
    failed = result.get_task("shot.shot_001.generate_keyframe")
    assert failed is not None
    assert failed.status == "failed"
    assert failed.attempts == 3
    assert failed.error_category == "transient"
    dependent = result.get_task("shot.shot_001.generate_motion_video")
    assert dependent is not None
    assert dependent.status == "skipped"
    assert (
        executor.dag_builder.cache_store.latest_valid_manifest("shot.shot_001.generate_keyframe")
        is None
    )


def test_executor_rejects_invalid_max_concurrency(tmp_path: Path) -> None:
    executor = _make_executor(tmp_path)
    storyboard = _load_storyboard()
    with pytest.raises(ValueError, match="max_concurrency"):
        executor.execute(
            WorkflowExecutionRequest(
                storyboard=storyboard,
                task_handlers=_default_handlers(),
                max_concurrency=0,
            )
        )
    with pytest.raises(ValueError, match="default_max_concurrency"):
        WorkflowExecutor(
            dag_builder=WorkflowDagBuilder(cache_root=tmp_path / "c2"),
            default_max_concurrency=0,
        )


def test_executor_self_heals_when_cached_output_is_deleted_or_corrupted(tmp_path: Path) -> None:
    executor = _make_executor(tmp_path)
    storyboard = _load_storyboard()
    calls: list[str] = []
    handlers = _default_handlers(calls, threading.Lock())

    first = executor.execute(
        WorkflowExecutionRequest(storyboard=storyboard, task_handlers=handlers, run_id="heal_1")
    )
    assert first.status == "succeeded"
    kf_rec = first.get_task("shot.shot_001.generate_keyframe")
    assert kf_rec is not None
    kf_file = kf_rec.output_paths[0]
    assert kf_file.exists()

    # Delete cached output -> Run 2 must regenerate keyframe and downstream dependents only.
    kf_file.unlink()
    calls.clear()
    second = executor.execute(
        WorkflowExecutionRequest(storyboard=storyboard, task_handlers=handlers, run_id="heal_2")
    )
    assert second.status == "succeeded"
    assert "shot.shot_001.generate_keyframe" in calls
    repaired_rec = second.get_task("shot.shot_001.generate_keyframe")
    assert repaired_rec is not None
    assert repaired_rec.status == "succeeded"
    assert repaired_rec.output_paths[0].exists()

    # Run 3 must reuse repaired cache without executing handlers.
    calls.clear()
    third = executor.execute(
        WorkflowExecutionRequest(storyboard=storyboard, task_handlers=handlers, run_id="heal_3")
    )
    assert third.status == "succeeded"
    assert third.cached_count == 14
    assert calls == []

    # Corrupt cached output on disk -> Run 4 must regenerate and replace invalid manifest.
    repaired_rec.output_paths[0].write_bytes(b"corrupted-bytes")
    calls.clear()
    fourth = executor.execute(
        WorkflowExecutionRequest(storyboard=storyboard, task_handlers=handlers, run_id="heal_4")
    )
    assert fourth.status == "succeeded"
    assert "shot.shot_001.generate_keyframe" in calls

    calls.clear()
    fifth = executor.execute(
        WorkflowExecutionRequest(storyboard=storyboard, task_handlers=handlers, run_id="heal_5")
    )
    assert fifth.status == "succeeded"
    assert fifth.cached_count == 14
    assert calls == []


def test_executor_concurrent_same_task_publication_preserves_cache_integrity(
    tmp_path: Path,
) -> None:
    executor_a = _make_executor(tmp_path)
    executor_b = _make_executor(tmp_path)
    storyboard = _load_storyboard()
    barrier = threading.Barrier(2)

    def _handlers_for(tag: str) -> dict[str, WorkflowTaskHandler]:
        base = _default_handlers()

        def _kf(context: WorkflowTaskContext) -> WorkflowTaskOutput:
            if context.task.shot_id == "shot_001":
                barrier.wait(timeout=2.0)
            out = context.staging_dir / "frame.png"
            out.write_bytes(f"{tag}-{context.task.task_id}".encode())
            return WorkflowTaskOutput(output_paths=(out,))

        base["generate_keyframe"] = _kf
        return base

    results: list[WorkflowExecutionResult] = []
    errors: list[BaseException] = []

    def _run(ex: WorkflowExecutor, tag: str) -> None:
        try:
            res = ex.execute(
                WorkflowExecutionRequest(
                    storyboard=storyboard,
                    task_handlers=_handlers_for(tag),
                    run_id=f"conc_{tag}",
                )
            )
            results.append(res)
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    t1 = threading.Thread(target=_run, args=(executor_a, "alpha"))
    t2 = threading.Thread(target=_run, args=(executor_b, "beta"))
    t1.start()
    t2.start()
    t1.join(timeout=5.0)
    t2.join(timeout=5.0)

    assert not errors
    assert len(results) == 2
    for res in results:
        assert res.status == "succeeded"

    rec_a = results[0].get_task("shot.shot_001.generate_keyframe")
    rec_b = results[1].get_task("shot.shot_001.generate_keyframe")
    assert rec_a is not None and rec_b is not None
    assert rec_a.output_bundle_hash == rec_b.output_bundle_hash
    assert rec_a.output_paths == rec_b.output_paths
    decision = executor_a.dag_builder.cache_store.evaluate_fingerprint(
        "shot.shot_001.generate_keyframe",
        rec_a.fingerprint or "",
    )
    assert decision.cache_status == "hit"


def test_executor_multifile_publication_failure_rolls_back_without_cache(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    executor = _make_executor(tmp_path)
    storyboard = _load_storyboard()
    handlers = _default_handlers()

    def _multifile_kf(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        if context.task.shot_id == "shot_001":
            f1 = context.staging_dir / "first.png"
            f2 = context.staging_dir / "nested" / "second.png"
            f2.parent.mkdir(parents=True, exist_ok=True)
            f1.write_bytes(b"first")
            f2.write_bytes(b"second")
            return WorkflowTaskOutput(output_paths=(f1, f2))
        out = context.staging_dir / "kf.png"
        out.write_bytes(b"ok")
        return WorkflowTaskOutput(output_paths=(out,))

    handlers["generate_keyframe"] = _multifile_kf

    original_replace = Path.replace

    def _failing_replace(self: Path, target: Path) -> Path:
        if "shot.shot_001.generate_keyframe" in str(target) and target.name == "second.png":
            raise OSError("simulated mid-publish failure")
        return original_replace(self, target)

    monkeypatch.setattr(Path, "replace", _failing_replace)

    result = executor.execute(
        WorkflowExecutionRequest(storyboard=storyboard, task_handlers=handlers, run_id="fail_pub")
    )
    assert result.status == "failed"
    failed = result.get_task("shot.shot_001.generate_keyframe")
    assert failed is not None
    assert failed.status == "failed"
    assert failed.fingerprint is not None

    publish_dir = (
        tmp_path
        / "cache"
        / "artifacts"
        / "shot.shot_001.generate_keyframe"
        / failed.fingerprint
    )
    assert not (publish_dir / "first.png").exists()
    assert not (publish_dir / "nested" / "second.png").exists()
    assert not list(publish_dir.rglob("*.tmp"))
    assert (
        executor.dag_builder.cache_store.latest_valid_manifest("shot.shot_001.generate_keyframe")
        is None
    )


def test_executor_cleanup_exception_in_finally_does_not_mask_failure(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    executor = _make_executor(tmp_path)
    storyboard = _load_storyboard()
    handlers = _default_handlers()

    def _failing_kf(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        if context.task.shot_id == "shot_001":
            raise PermanentTaskError("primary failure")
        out = context.staging_dir / "kf.png"
        out.write_bytes(b"ok")
        return WorkflowTaskOutput(output_paths=(out,))

    handlers["generate_keyframe"] = _failing_kf

    def _bad_rmdir(self: Path) -> None:
        raise OSError("cannot rmdir")

    monkeypatch.setattr(Path, "rmdir", _bad_rmdir)

    result = executor.execute(
        WorkflowExecutionRequest(storyboard=storyboard, task_handlers=handlers, run_id="run_rmdir")
    )
    assert result.status == "failed"
    failed = result.get_task("shot.shot_001.generate_keyframe")
    assert failed is not None
    assert failed.status == "failed"
    assert failed.error == "primary failure"


def test_executor_concurrent_executions_sharing_run_id_succeed(tmp_path: Path) -> None:
    executor = _make_executor(tmp_path)
    storyboard = _load_storyboard()
    barrier = threading.Barrier(2)

    def _handlers() -> dict[str, WorkflowTaskHandler]:
        base = _default_handlers()

        def _val(context: WorkflowTaskContext) -> WorkflowTaskOutput:
            barrier.wait(timeout=2.0)
            out = context.staging_dir / "validated.json"
            out.write_text("ok", encoding="utf-8")
            return WorkflowTaskOutput(output_paths=(out,))

        base["validate_storyboard"] = _val
        return base

    results: list[WorkflowExecutionResult] = []
    errors: list[BaseException] = []

    def _run() -> None:
        try:
            results.append(
                executor.execute(
                    WorkflowExecutionRequest(
                        storyboard=storyboard,
                        task_handlers=_handlers(),
                        run_id="shared_run_id",
                    )
                )
            )
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    t1 = threading.Thread(target=_run)
    t2 = threading.Thread(target=_run)
    t1.start()
    t2.start()
    t1.join(timeout=5.0)
    t2.join(timeout=5.0)

    assert not errors
    assert len(results) == 2
    assert all(r.status == "succeeded" for r in results)


def test_executor_normalizes_relative_paths_across_cwd_changes(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    workspace_a = tmp_path / "ws_a"
    workspace_b = tmp_path / "ws_b"
    workspace_a.mkdir()
    workspace_b.mkdir()
    storyboard = _load_storyboard()

    monkeypatch.chdir(workspace_a)
    dag_builder = WorkflowDagBuilder(cache_root=Path("rel_cache/tasks"))
    executor = WorkflowExecutor(
        dag_builder=dag_builder,
        artifacts_root=Path("rel_cache/artifacts"),
        staging_root=Path("rel_cache/staging"),
    )
    assert executor.artifacts_root.is_absolute()
    assert executor.staging_root.is_absolute()

    first = executor.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=_default_handlers(),
            run_id="rel_1",
        )
    )
    assert first.status == "succeeded"

    monkeypatch.chdir(workspace_b)
    calls: list[str] = []
    second = executor.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=_default_handlers(calls, threading.Lock()),
            run_id="rel_2",
        )
    )
    assert second.status == "succeeded"
    assert second.cached_count == 14
    assert calls == []


def test_executor_computes_each_task_fingerprint_once_per_execution(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    executor = _make_executor(tmp_path)
    storyboard = _load_storyboard()
    counts: Counter[str] = Counter()
    original_build = executor.dag_builder.fingerprint_builder.build

    def _counting_build(*args: object, **kwargs: object) -> object:
        task = kwargs.get("task")
        if isinstance(task, WorkflowTask):
            counts[task.task_id] += 1
        return original_build(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(executor.dag_builder.fingerprint_builder, "build", _counting_build)

    first = executor.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=_default_handlers(),
            run_id="fp_once_1",
        )
    )
    assert first.status == "succeeded"
    assert all(count == 1 for count in counts.values())
    assert len(counts) == 14

    counts.clear()
    second = executor.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=_default_handlers(),
            run_id="fp_once_2",
        )
    )
    assert second.status == "succeeded"
    assert all(count == 1 for count in counts.values())
    assert len(counts) == 14


def test_executor_multifile_nested_outputs_and_upstream_propagation(tmp_path: Path) -> None:
    executor = _make_executor(tmp_path)
    storyboard = _load_storyboard()
    handlers = _default_handlers()
    observed_video_inputs: list[tuple[Path, ...]] = []

    def _nested_kf(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        primary = context.staging_dir / "frame.png"
        meta = context.staging_dir / "meta" / "info.json"
        meta.parent.mkdir(parents=True, exist_ok=True)
        primary.write_bytes(b"png")
        meta.write_text('{"ok": true}', encoding="utf-8")
        return WorkflowTaskOutput(output_paths=(primary, meta))

    def _capturing_video(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        kf_task = f"shot.{context.task.shot_id}.generate_keyframe"
        observed_video_inputs.append(context.upstream_artifacts[kf_task])
        out = context.staging_dir / "video.mp4"
        out.write_bytes(b"mp4")
        return WorkflowTaskOutput(output_paths=(out,))

    handlers["generate_keyframe"] = _nested_kf
    handlers["generate_motion_video"] = _capturing_video

    first = executor.execute(
        WorkflowExecutionRequest(storyboard=storyboard, task_handlers=handlers, run_id="nested_1")
    )
    assert first.status == "succeeded"
    kf_rec = first.get_task("shot.shot_001.generate_keyframe")
    assert kf_rec is not None
    assert len(kf_rec.output_paths) == 2
    assert any(
        path.name == "info.json" and path.parent.name == "meta"
        for path in kf_rec.output_paths
    )
    assert all(len(paths) == 2 for paths in observed_video_inputs)

    # Modify shot_001 motion_prompt only -> shot_001 keyframe is cached, video re-runs and still
    # receives both cached keyframe paths via upstream_artifacts.
    observed_video_inputs.clear()
    payload = storyboard.model_dump(mode="json")
    payload["shots"][0]["motion_prompt"] = "faster camera push"
    modified = Storyboard.model_validate(payload)
    second = executor.execute(
        WorkflowExecutionRequest(storyboard=modified, task_handlers=handlers, run_id="nested_2")
    )
    assert second.status == "succeeded"
    assert len(observed_video_inputs) == 1
    assert observed_video_inputs[0] == kf_rec.output_paths


@pytest.mark.parametrize("case", ["empty", "directory", "duplicate", "symlink_escape", "bad_type"])
def test_executor_rejects_invalid_output_shapes_and_symlinks(
    tmp_path: Path,
    case: str,
) -> None:
    executor = _make_executor(tmp_path)
    storyboard = _load_storyboard()
    handlers = _default_handlers()
    outside = tmp_path / "secret.txt"
    outside.write_text("secret", encoding="utf-8")

    def _invalid_kf(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        if context.task.shot_id != "shot_001":
            out = context.staging_dir / "kf.png"
            out.write_bytes(b"ok")
            return WorkflowTaskOutput(output_paths=(out,))
        if case == "empty":
            return WorkflowTaskOutput(output_paths=())
        if case == "directory":
            sub = context.staging_dir / "subdir"
            sub.mkdir()
            return WorkflowTaskOutput(output_paths=(sub,))
        if case == "duplicate":
            out = context.staging_dir / "dup.png"
            out.write_bytes(b"dup")
            return WorkflowTaskOutput(output_paths=(out, out))
        if case == "symlink_escape":
            link = context.staging_dir / "escape.txt"
            link.symlink_to(outside)
            return WorkflowTaskOutput(output_paths=(link,))
        return "not-a-task-output"  # type: ignore[return-value]

    handlers["generate_keyframe"] = _invalid_kf

    result = executor.execute(
        WorkflowExecutionRequest(storyboard=storyboard, task_handlers=handlers)
    )
    assert result.status == "failed"
    failed = result.get_task("shot.shot_001.generate_keyframe")
    assert failed is not None
    assert failed.status == "failed"
    assert failed.error_category == "permanent"
    assert (
        executor.dag_builder.cache_store.latest_valid_manifest("shot.shot_001.generate_keyframe")
        is None
    )


def test_executor_concurrency_one_four_and_request_max_attempts_override(
    tmp_path: Path,
) -> None:
    executor = _make_executor(
        tmp_path,
        retry_policy=RetryPolicy(max_attempts=4, base_delay_sec=0.0, jitter_ratio=0.0),
    )
    storyboard = _load_storyboard()
    lock = threading.Lock()
    active = 0
    peak_one = 0

    def _seq_handlers() -> dict[str, WorkflowTaskHandler]:
        base = _default_handlers()

        def _wrap(stage: str) -> WorkflowTaskHandler:
            inner = base[stage]

            def _fn(context: WorkflowTaskContext) -> WorkflowTaskOutput:
                nonlocal active, peak_one
                with lock:
                    active += 1
                    peak_one = max(peak_one, active)
                time.sleep(0.005)
                try:
                    return inner(context)
                finally:
                    with lock:
                        active -= 1

            return _fn

        return {stage: _wrap(stage) for stage in base}

    res_seq = executor.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=_seq_handlers(),
            run_id="seq_1",
            max_concurrency=1,
        )
    )
    assert res_seq.status == "succeeded"
    assert peak_one == 1

    # Fresh cache root for concurrency=4 and max_attempts=1 override
    executor_high = _make_executor(
        tmp_path / "high",
        retry_policy=RetryPolicy(max_attempts=4, base_delay_sec=0.0, jitter_ratio=0.0),
    )
    active_hi = 0
    peak_hi = 0
    reached_three = threading.Event()
    count_hi = 0

    def _hi_handlers() -> dict[str, WorkflowTaskHandler]:
        base = _default_handlers()

        def _parallel(context: WorkflowTaskContext) -> WorkflowTaskOutput:
            nonlocal active_hi, peak_hi, count_hi
            if context.task.stage in ("generate_keyframe", "generate_narration"):
                with lock:
                    active_hi += 1
                    peak_hi = max(peak_hi, active_hi)
                    count_hi += 1
                    if count_hi >= 3:
                        reached_three.set()
                reached_three.wait(timeout=1.0)
                time.sleep(0.02)
                with lock:
                    active_hi -= 1
            out = context.staging_dir / f"{context.task.stage}.txt"
            out.write_text(context.task.task_id, encoding="utf-8")
            return WorkflowTaskOutput(output_paths=(out,))

        return {stage: _parallel for stage in base}

    res_hi = executor_high.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=_hi_handlers(),
            run_id="hi_4",
            max_concurrency=4,
        )
    )
    assert res_hi.status == "succeeded"
    assert peak_hi >= 3

    # Request max_attempts=1 overrides executor's max_attempts=4.
    executor_ovr = _make_executor(
        tmp_path / "ovr",
        retry_policy=RetryPolicy(max_attempts=4, base_delay_sec=0.0, jitter_ratio=0.0),
    )
    handlers_ovr = _default_handlers()
    attempts_seen = 0

    def _transient_once(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        nonlocal attempts_seen
        if context.task.shot_id == "shot_001":
            attempts_seen += 1
            raise TransientTaskError("fail on first attempt")
        out = context.staging_dir / "kf.png"
        out.write_bytes(b"ok")
        return WorkflowTaskOutput(output_paths=(out,))

    handlers_ovr["generate_keyframe"] = _transient_once
    res_ovr = executor_ovr.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=handlers_ovr,
            run_id="ovr_1",
            max_attempts=1,
        )
    )
    assert res_ovr.status == "failed"
    assert attempts_seen == 1
    ovr_rec = res_ovr.get_task("shot.shot_001.generate_keyframe")
    assert ovr_rec is not None and ovr_rec.attempts == 1


def test_executor_inflight_independent_branch_completes_when_other_branch_fails(
    tmp_path: Path,
) -> None:
    executor = _make_executor(tmp_path)
    storyboard = _load_storyboard()
    handlers = _default_handlers()

    shot2_started = threading.Event()
    shot1_failed = threading.Event()

    def _coordinated_kf(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        if context.task.shot_id == "shot_002":
            shot2_started.set()
            assert shot1_failed.wait(timeout=2.0)
            out = context.staging_dir / "kf2.png"
            out.write_bytes(b"shot2-ok")
            return WorkflowTaskOutput(output_paths=(out,))
        if context.task.shot_id == "shot_001":
            assert shot2_started.wait(timeout=2.0)
            try:
                raise PermanentTaskError("shot1 failed while shot2 in flight")
            finally:
                shot1_failed.set()
        out = context.staging_dir / "kf.png"
        out.write_bytes(b"ok")
        return WorkflowTaskOutput(output_paths=(out,))

    handlers["generate_keyframe"] = _coordinated_kf
    result = executor.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=handlers,
            run_id="inflight_fail",
            max_concurrency=2,
        )
    )
    assert result.status == "failed"
    shot2_kf = result.get_task("shot.shot_002.generate_keyframe")
    shot2_vid = result.get_task("shot.shot_002.generate_motion_video")
    shot1_vid = result.get_task("shot.shot_001.generate_motion_video")
    assembly = result.get_task("global.assemble_final")
    assert shot2_kf is not None and shot2_kf.status == "succeeded"
    assert shot2_vid is not None and shot2_vid.status == "succeeded"
    assert shot1_vid is not None and shot1_vid.status == "skipped"
    assert assembly is not None and assembly.status == "skipped"
