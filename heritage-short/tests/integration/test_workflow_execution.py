from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from _pytest.monkeypatch import MonkeyPatch

from heritage_short.application.ports.workflow_engine import (
    TransientTaskError,
    WorkflowExecutionRequest,
    WorkflowTaskContext,
    WorkflowTaskHandler,
    WorkflowTaskOutput,
)
from heritage_short.bootstrap.wiring import build_services
from heritage_short.domain.models import Storyboard


def _load_storyboard() -> Storyboard:
    data = json.loads(Path("tests/fixtures/storyboard_valid.json").read_text(encoding="utf-8"))
    return Storyboard.model_validate(data)


def _configure_env(monkeypatch: MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HERITAGE_SHORT_RUNTIME_DIR", str(tmp_path / "pipeline-data"))
    monkeypatch.setenv("HERITAGE_SHORT_RUNS_JSONL", str(tmp_path / "runs.jsonl"))
    monkeypatch.setenv(
        "HERITAGE_SHORT_SCHEMA_PATH",
        str(Path("schema/storyboard.schema.json").resolve()),
    )
    monkeypatch.setenv("HERITAGE_SHORT_WORKFLOW_RETRY_BASE_DELAY_SEC", "0.0")
    monkeypatch.setenv("HERITAGE_SHORT_WORKFLOW_RETRY_MAX_DELAY_SEC", "0.0")


def _handlers(
    calls: list[str],
    fail_once_task: str | None = None,
) -> dict[str, WorkflowTaskHandler]:
    def _make_handler(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        calls.append(f"{context.task.task_id}:{context.attempt}")
        if fail_once_task == context.task.task_id and context.attempt == 1:
            raise TransientTaskError("transient provider glitch", retry_after_sec=0.0)
        artifact = context.staging_dir / f"{context.task.stage}.txt"
        artifact.write_text(f"{context.task.task_id}:{context.fingerprint}", encoding="utf-8")
        return WorkflowTaskOutput(output_paths=(artifact,))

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
    return {stage: _make_handler for stage in stages}


def test_wired_workflow_engine_executes_and_integrates_with_planner(
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
) -> None:
    _configure_env(monkeypatch, tmp_path)
    services = build_services(project_root=Path.cwd())
    storyboard_path = Path("tests/fixtures/storyboard_valid.json")
    storyboard = _load_storyboard()

    plan_before = services.planner.build(storyboard, storyboard_path)
    assert plan_before.cache_hits == 0
    assert plan_before.cache_misses == 14

    calls_run_1: list[str] = []
    exec_1 = services.workflow_engine.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=_handlers(calls_run_1, fail_once_task="shot.shot_001.generate_narration"),
            run_id="integration_run_1",
        )
    )
    assert exec_1.status == "succeeded"
    assert exec_1.succeeded_count == 14
    assert "shot.shot_001.generate_narration:1" in calls_run_1
    assert "shot.shot_001.generate_narration:2" in calls_run_1

    plan_after = services.planner.build(storyboard, storyboard_path)
    assert plan_after.cache_hits == 14
    assert plan_after.cache_misses == 0

    calls_run_2: list[str] = []
    exec_2 = services.workflow_engine.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=_handlers(calls_run_2),
            run_id="integration_run_2",
        )
    )
    assert exec_2.status == "succeeded"
    assert exec_2.cached_count == 14
    assert calls_run_2 == []


def test_wired_workflow_max_concurrency_setting_and_request_override(
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
) -> None:
    _configure_env(monkeypatch, tmp_path)
    monkeypatch.setenv("HERITAGE_SHORT_WORKFLOW_MAX_CONCURRENCY", "3")
    services = build_services(project_root=Path.cwd())
    storyboard = _load_storyboard()

    lock = threading.Lock()
    active = 0
    peak_active = 0
    barrier_reached = threading.Event()
    parallel_count = 0

    def _concurrency_handler(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        nonlocal active, peak_active, parallel_count
        if context.task.stage in ("generate_keyframe", "generate_narration"):
            with lock:
                active += 1
                peak_active = max(peak_active, active)
                parallel_count += 1
                if parallel_count >= 3:
                    barrier_reached.set()
            barrier_reached.wait(timeout=1.0)
            time.sleep(0.02)
            with lock:
                active -= 1
        out = context.staging_dir / f"{context.task.stage}.txt"
        out.write_text(context.task.task_id, encoding="utf-8")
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
    handlers = {stage: _concurrency_handler for stage in stages}

    # Without request override, configured setting (3) applies.
    result_default = services.workflow_engine.execute(
        WorkflowExecutionRequest(storyboard=storyboard, task_handlers=handlers, run_id="conc_3")
    )
    assert result_default.status == "succeeded"
    assert barrier_reached.is_set()
    assert peak_active == 3

    # Explicit request override (1) takes precedence over setting (3).
    peak_override = 0
    active_override = 0

    def _override_handler(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        nonlocal peak_override, active_override
        with lock:
            active_override += 1
            peak_override = max(peak_override, active_override)
        time.sleep(0.01)
        with lock:
            active_override -= 1
        out = context.staging_dir / f"{context.task.stage}.txt"
        out.write_text(f"v2:{context.task.task_id}", encoding="utf-8")
        return WorkflowTaskOutput(output_paths=(out,))

    override_payload = storyboard.model_dump(mode="json")
    override_payload["shots"][0]["image_prompt"] = "force fresh execution"
    override_storyboard = Storyboard.model_validate(override_payload)
    override_handlers = {stage: _override_handler for stage in stages}

    result_override = services.workflow_engine.execute(
        WorkflowExecutionRequest(
            storyboard=override_storyboard,
            task_handlers=override_handlers,
            run_id="conc_1",
            max_concurrency=1,
        )
    )
    assert result_override.status == "succeeded"
    assert peak_override == 1
