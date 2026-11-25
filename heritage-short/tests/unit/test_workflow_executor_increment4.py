from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from heritage_short.adapters.filesystem.jsonl_event_sink import JsonlWorkflowEventSink
from heritage_short.adapters.filesystem.workflow_state_store import FilesystemWorkflowStateStore
from heritage_short.application.ports.workflow_engine import (
    PermanentTaskError,
    TransientTaskError,
    WorkflowDryRunRequest,
    WorkflowExecutionRequest,
    WorkflowInvalidationRequest,
    WorkflowTaskContext,
    WorkflowTaskHandler,
    WorkflowTaskOutput,
)
from heritage_short.application.ports.workflow_state import (
    ConcurrentCacheAccessError,
    MissingWorkflowStateError,
    WorkflowEventSinkPort,
    WorkflowRunEvent,
    WorkflowRunState,
    WorkflowTaskStateRecord,
)
from heritage_short.domain.models import Storyboard
from heritage_short.infrastructure.logging_jsonl import JsonlLogger
from heritage_short.workflow.dag_builder import WorkflowDagBuilder
from heritage_short.workflow.executor import WorkflowExecutor
from heritage_short.workflow.retry import RetryPolicy


def _load_storyboard(path: str = "tests/fixtures/storyboard_valid.json") -> Storyboard:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return Storyboard.model_validate(data)


def _make_executor(
    tmp_path: Path,
    *,
    with_state: bool = True,
    event_sink: WorkflowEventSinkPort | None = None,
) -> tuple[WorkflowExecutor, FilesystemWorkflowStateStore | None]:
    runtime_dir = tmp_path / "pipeline-data"
    artifacts_root = runtime_dir / "cache" / "artifacts"
    state_store = (
        FilesystemWorkflowStateStore(runtime_dir=runtime_dir, artifacts_root=artifacts_root)
        if with_state
        else None
    )
    dag_builder = WorkflowDagBuilder(cache_root=runtime_dir / "cache" / "tasks")
    executor = WorkflowExecutor(
        dag_builder=dag_builder,
        artifacts_root=artifacts_root,
        staging_root=runtime_dir / "tmp" / "workflow",
        retry_policy=RetryPolicy(max_attempts=3, base_delay_sec=0.0, jitter_ratio=0.0),
        state_store=state_store,
        event_sink=event_sink,
        sleep_fn=lambda _s: None,
        random_fn=lambda: 0.0,
    )
    return executor, state_store


def _handlers(
    calls: list[str] | None = None,
    lock: threading.Lock | None = None,
) -> dict[str, WorkflowTaskHandler]:
    def _fn(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        if calls is not None:
            if lock is not None:
                with lock:
                    calls.append(context.task.task_id)
            else:
                calls.append(context.task.task_id)
        out = context.staging_dir / f"{context.task.stage}.json"
        out.write_text(
            json.dumps({"task_id": context.task.task_id, "fp": context.fingerprint}),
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
    return {stage: _fn for stage in stages}


def test_resume_after_interruption_preserves_identity_and_reuses_valid_tasks(
    tmp_path: Path,
) -> None:
    executor, state_store = _make_executor(tmp_path)
    assert state_store is not None
    storyboard = _load_storyboard()

    calls_1: list[str] = []
    first = executor.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=_handlers(calls_1, threading.Lock()),
            run_id="run_interrupt_1",
        )
    )
    assert first.status == "succeeded"

    # Simulate process interruption mid-run: keyframe was running, video/assembly pending.
    persisted = state_store.load_run_state("run_interrupt_1")
    assert persisted is not None
    original_created_at = persisted.created_at
    mutated_tasks = dict(persisted.tasks)
    kf_rec = mutated_tasks["shot.shot_001.generate_keyframe"]
    mutated_tasks["shot.shot_001.generate_keyframe"] = WorkflowTaskStateRecord(
        **{**kf_rec.__dict__, "status": "running", "output_bundle_hash": None, "output_paths": ()}
    )
    mutated_tasks["shot.shot_001.generate_motion_video"] = WorkflowTaskStateRecord(
        **{**mutated_tasks["shot.shot_001.generate_motion_video"].__dict__, "status": "pending"}
    )
    state_store.save_run_state(
        WorkflowRunState(**{**persisted.__dict__, "status": "interrupted", "tasks": mutated_tasks})
    )

    dry = executor.build_dry_run(
        storyboard,
        WorkflowDryRunRequest(resume_run_id="run_interrupt_1"),
    )
    dry_map = {d.task_id: d for d in dry.decisions}
    assert dry_map["shot.shot_001.generate_keyframe"].reason == "resume_interrupted_task"
    assert dry_map["shot.shot_002.generate_keyframe"].reason == "resumed_valid_cache"

    calls_2: list[str] = []
    resumed = executor.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=_handlers(calls_2, threading.Lock()),
            resume_run_id="run_interrupt_1",
        )
    )
    assert resumed.run_id == "run_interrupt_1"
    assert resumed.resumed is True
    assert resumed.status == "succeeded"
    assert "shot.shot_001.generate_keyframe" in calls_2
    assert "shot.shot_002.generate_keyframe" not in calls_2

    after_state = state_store.load_run_state("run_interrupt_1")
    assert after_state is not None
    assert after_state.created_at == original_created_at
    assert after_state.resume_count == 1
    assert after_state.status == "completed"

    # Resuming an already-completed run with unchanged inputs is idempotent.
    calls_3: list[str] = []
    idempotent = executor.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=_handlers(calls_3, threading.Lock()),
            resume_run_id="run_interrupt_1",
        )
    )
    assert idempotent.run_id == "run_interrupt_1"
    assert idempotent.cached_count == 14
    assert calls_3 == []


def test_resume_rejects_missing_state_conflicting_run_id_and_duplicate_new_run_id(
    tmp_path: Path,
) -> None:
    executor, _ = _make_executor(tmp_path)
    storyboard = _load_storyboard()

    with pytest.raises(MissingWorkflowStateError):
        executor.execute(
            WorkflowExecutionRequest(
                storyboard=storyboard,
                task_handlers=_handlers(),
                resume_run_id="does_not_exist",
            )
        )

    with pytest.raises(ValueError, match="Conflicting run_id"):
        executor.execute(
            WorkflowExecutionRequest(
                storyboard=storyboard,
                task_handlers=_handlers(),
                run_id="run_a",
                resume_run_id="run_b",
            )
        )

    executor.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=_handlers(),
            run_id="unique_run",
        )
    )
    with pytest.raises(ValueError, match="already exists"):
        executor.execute(
            WorkflowExecutionRequest(
                storyboard=storyboard,
                task_handlers=_handlers(),
                run_id="unique_run",
            )
        )


def test_resume_detects_stale_fingerprint_corrupt_cache_and_reruns_failed_tasks(
    tmp_path: Path,
) -> None:
    executor, state_store = _make_executor(tmp_path)
    assert state_store is not None
    storyboard = _load_storyboard()

    # Run 1 fails on shot_001 keyframe permanently -> video and assembly skipped.
    handlers_1 = _handlers()

    def _fail_shot1(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        if context.task.shot_id == "shot_001":
            raise PermanentTaskError("bad prompt")
        out = context.staging_dir / "kf.json"
        out.write_text("ok", encoding="utf-8")
        return WorkflowTaskOutput(output_paths=(out,))

    handlers_1["generate_keyframe"] = _fail_shot1
    res_1 = executor.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=handlers_1,
            run_id="run_recover",
        )
    )
    assert res_1.status == "failed"

    # Delete shot_002 keyframe output on disk even though state says succeeded.
    shot2_kf = res_1.get_task("shot.shot_002.generate_keyframe")
    assert shot2_kf is not None
    shot2_kf.output_paths[0].unlink()

    # Also change shot_002 narration text -> stale fingerprint on shot_002 narration.
    payload = storyboard.model_dump(mode="json")
    payload["shots"][1]["narration_text"] = "updated narration for shot two"
    updated_sb = Storyboard.model_validate(payload)

    dry = executor.build_dry_run(
        updated_sb,
        WorkflowDryRunRequest(resume_run_id="run_recover"),
    )
    dry_map = {d.task_id: d for d in dry.decisions}
    assert dry_map["shot.shot_001.generate_keyframe"].reason == "resume_failed_or_skipped"
    assert dry_map["shot.shot_001.generate_motion_video"].reason == "resume_failed_or_skipped"
    assert dry_map["shot.shot_002.generate_keyframe"].reason == "invalid_output_missing"
    assert dry_map["shot.shot_002.generate_narration"].reason == "resume_stale_fingerprint"
    assert dry_map["shot.shot_001.generate_narration"].reason == "resumed_valid_cache"

    calls_2: list[str] = []
    res_2 = executor.execute(
        WorkflowExecutionRequest(
            storyboard=updated_sb,
            task_handlers=_handlers(calls_2, threading.Lock()),
            resume_run_id="run_recover",
        )
    )
    assert res_2.status == "succeeded"
    assert "shot.shot_001.generate_keyframe" in calls_2
    assert "shot.shot_002.generate_keyframe" in calls_2
    assert "shot.shot_002.generate_narration" in calls_2
    assert "shot.shot_001.generate_narration" not in calls_2


def test_selective_execution_shot_stage_intersection_and_target_expansion_on_resume(
    tmp_path: Path,
) -> None:
    executor, state_store = _make_executor(tmp_path)
    assert state_store is not None
    storyboard = _load_storyboard()

    # Shot-only targeting: runs shot_002 + required upstream, excludes shot_001/music/assembly.
    calls_1: list[str] = []
    res_shot2 = executor.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=_handlers(calls_1, threading.Lock()),
            run_id="run_expand",
            target_shots=("shot_002",),
        )
    )
    assert res_shot2.status == "succeeded"
    assert res_shot2.excluded_count == 8
    assert res_shot2.get_task("global.assemble_final").status == "excluded"  # type: ignore[union-attr]
    assert res_shot2.get_task("shot.shot_001.generate_keyframe").status == "excluded"  # type: ignore[union-attr]
    assert "global.prepare_reference_sheet" in calls_1
    assert "shot.shot_002.generate_keyframe" in calls_1
    assert "shot.shot_001.generate_keyframe" not in calls_1

    # Narrowing on resume is rejected.
    with pytest.raises(ValueError, match="Cannot narrow targets"):
        executor.execute(
            WorkflowExecutionRequest(
                storyboard=storyboard,
                task_handlers=_handlers(),
                resume_run_id="run_expand",
                target_stages=("generate_keyframe",),
                target_shots=("shot_002",),
            )
        )

    # Expanding targets on resume includes shot_001 + shot_002 without rerunning valid shot_002.
    calls_2: list[str] = []
    res_expanded = executor.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=_handlers(calls_2, threading.Lock()),
            resume_run_id="run_expand",
            target_shots=("shot_001", "shot_002"),
        )
    )
    assert res_expanded.status == "succeeded"
    assert "shot.shot_001.generate_keyframe" in calls_2
    assert "shot.shot_002.generate_keyframe" not in calls_2
    persisted = state_store.load_run_state("run_expand")
    assert persisted is not None
    assert persisted.target_shots == ("shot_001", "shot_002")

    # Stage + shot intersection runs only that single shot's stage + upstream deps.
    calls_3: list[str] = []
    res_inter = executor.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=_handlers(calls_3, threading.Lock()),
            run_id="run_intersection",
            target_stages=("generate_narration",),
            target_shots=("shot_001",),
        )
    )
    assert res_inter.status == "succeeded"
    assert res_inter.get_task("shot.shot_001.generate_narration").status == "cached"  # type: ignore[union-attr]
    assert res_inter.get_task("shot.shot_001.build_subtitle_timing").status == "excluded"  # type: ignore[union-attr]
    assert calls_3 == []


def test_invalid_targeting_rejected_before_any_execution_or_state_mutation(
    tmp_path: Path,
) -> None:
    executor, state_store = _make_executor(tmp_path)
    assert state_store is not None
    storyboard = _load_storyboard()
    calls: list[str] = []

    for kwargs in [
        {"target_stages": ()},
        {"target_shots": ()},
        {"full_run": False},
        {"full_run": True, "target_shots": ("shot_001",)},
        {"target_stages": ("nonexistent_stage",)},
        {"target_shots": ("shot_999",)},
        {"target_stages": ("assemble_final",), "target_shots": ("shot_001",)},
    ]:
        with pytest.raises(ValueError):
            executor.execute(
                WorkflowExecutionRequest(
                    storyboard=storyboard,
                    task_handlers=_handlers(calls),
                    run_id="should_not_persist",
                    **kwargs,  # type: ignore[arg-type]
                )
            )
    assert calls == []
    assert state_store.load_run_state("should_not_persist") is None


def test_force_regeneration_and_global_cache_invalidation(tmp_path: Path) -> None:
    executor, _ = _make_executor(tmp_path)
    storyboard = _load_storyboard()

    executor.execute(
        WorkflowExecutionRequest(storyboard=storyboard, task_handlers=_handlers(), run_id="base")
    )

    # Force shot_001 keyframe only -> does not force prepare_reference_sheet or shot_002.
    dry_force = executor.build_dry_run(
        storyboard,
        WorkflowDryRunRequest(
            target_stages=("generate_keyframe",),
            target_shots=("shot_001",),
            force=True,
        ),
    )
    dry_map = {d.task_id: d for d in dry_force.decisions}
    assert dry_map["shot.shot_001.generate_keyframe"].cache_status == "forced"
    assert dry_map["global.prepare_reference_sheet"].cache_status == "hit"
    assert dry_map["shot.shot_002.generate_keyframe"].inclusion == "excluded"

    calls_force: list[str] = []
    res_force = executor.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=_handlers(calls_force, threading.Lock()),
            run_id="forced_run",
            target_stages=("generate_keyframe",),
            target_shots=("shot_001",),
            force=True,
        )
    )
    assert res_force.status == "succeeded"
    assert calls_force == ["shot.shot_001.generate_keyframe"]

    # Explicit global cache invalidation with cascade_downstream=True.
    outside_file = tmp_path / "keep_me.txt"
    outside_file.write_text("do not delete", encoding="utf-8")

    inv = executor.invalidate(
        WorkflowInvalidationRequest(
            storyboard=storyboard,
            task_ids=("shot.shot_001.generate_keyframe",),
            cascade_downstream=True,
        )
    )
    assert set(inv.invalidated_task_ids) == {
        "shot.shot_001.generate_keyframe",
        "shot.shot_001.generate_motion_video",
        "global.assemble_final",
    }
    assert outside_file.exists()

    dry_after_inv = executor.build_dry_run(storyboard)
    after_map = {d.task_id: d for d in dry_after_inv.decisions}
    assert after_map["shot.shot_001.generate_keyframe"].cache_status == "miss"
    assert after_map["shot.shot_001.generate_motion_video"].cache_status == "miss"
    assert after_map["global.assemble_final"].cache_status == "miss"
    assert after_map["shot.shot_002.generate_keyframe"].cache_status == "hit"
    assert after_map["global.prepare_reference_sheet"].cache_status == "hit"


def test_global_invalidation_blocked_while_active_run_holds_shared_cache_lock(
    tmp_path: Path,
) -> None:
    executor, _ = _make_executor(tmp_path)
    storyboard = _load_storyboard()
    entered = threading.Event()
    release = threading.Event()

    handlers = _handlers()

    def _blocking_val(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        entered.set()
        assert release.wait(timeout=3.0)
        out = context.staging_dir / "val.json"
        out.write_text("ok", encoding="utf-8")
        return WorkflowTaskOutput(output_paths=(out,))

    handlers["validate_storyboard"] = _blocking_val

    t = threading.Thread(
        target=lambda: executor.execute(
            WorkflowExecutionRequest(storyboard=storyboard, task_handlers=handlers, run_id="active")
        )
    )
    t.start()
    assert entered.wait(timeout=2.0)
    try:
        with pytest.raises(ConcurrentCacheAccessError):
            executor.invalidate(
                WorkflowInvalidationRequest(
                    storyboard=storyboard,
                    task_ids=("shot.shot_001.generate_keyframe",),
                )
            )
    finally:
        release.set()
        t.join(timeout=5.0)


def test_dry_run_never_mutates_state_cache_or_runs_handlers(tmp_path: Path) -> None:
    executor, state_store = _make_executor(tmp_path)
    assert state_store is not None
    storyboard = _load_storyboard()
    calls: list[str] = []

    dry = executor.build_dry_run(
        storyboard,
        WorkflowDryRunRequest(target_shots=("shot_001",), force=True),
    )
    assert dry.targets_count == 4
    assert dry.dependencies_count == 2
    assert dry.excluded_count == 8
    assert dry.forced_count == 4
    assert calls == []
    assert not list((tmp_path / "pipeline-data" / "workflow_state").glob("*/state.json"))
    val_cache_dir = tmp_path / "pipeline-data" / "cache" / "tasks" / "global.validate_storyboard"
    assert not val_cache_dir.exists()


def test_event_sink_logging_and_failure_isolation_and_concurrent_state_updates(
    tmp_path: Path,
) -> None:
    log_path = tmp_path / "runs.jsonl"
    sink = JsonlWorkflowEventSink(JsonlLogger(log_path))
    executor, state_store = _make_executor(tmp_path, event_sink=sink)
    assert state_store is not None
    storyboard = _load_storyboard()

    handlers = _handlers()

    def _retry_kf(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        if context.task.shot_id == "shot_001" and context.attempt == 1:
            raise TransientTaskError("retry once")
        time.sleep(0.01)
        out = context.staging_dir / "kf.json"
        out.write_text(context.task.task_id, encoding="utf-8")
        return WorkflowTaskOutput(output_paths=(out,))

    handlers["generate_keyframe"] = _retry_kf

    res = executor.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=handlers,
            run_id="run_events",
            max_concurrency=4,
        )
    )
    assert res.status == "succeeded"
    assert res.warnings == ()

    events = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    event_names = [e["event"] for e in events]
    assert "run_started" in event_names
    assert "run_completed" in event_names
    assert "workflow_task_running" in event_names
    assert "workflow_task_succeeded" in event_names

    loaded = state_store.load_run_state("run_events")
    assert loaded is not None
    assert loaded.status == "completed"
    assert len(loaded.tasks) == 14

    # Failing event sink must not fail or corrupt workflow execution.
    class _BrokenSink(WorkflowEventSinkPort):
        def emit(self, event: WorkflowRunEvent | object) -> None:
            del event
            raise RuntimeError("disk full on log")

    executor_broken, _ = _make_executor(tmp_path / "broken_sink", event_sink=_BrokenSink())
    res_broken = executor_broken.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=_handlers(),
            run_id="run_broken_sink",
        )
    )
    assert res_broken.status == "succeeded"
    assert res_broken.succeeded_count == 14
    assert any("event_sink_error" in w for w in res_broken.warnings)
