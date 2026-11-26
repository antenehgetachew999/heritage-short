"""Every handler invocation writes one `model_call` line to runs.jsonl; cache hits write none."""

from __future__ import annotations

import json
from pathlib import Path

from heritage_short.adapters.filesystem.jsonl_event_sink import JsonlWorkflowEventSink
from heritage_short.application.ports.workflow_engine import (
    WorkflowExecutionRequest,
    WorkflowTaskContext,
    WorkflowTaskHandler,
    WorkflowTaskOutput,
)
from heritage_short.domain.models import Storyboard
from heritage_short.infrastructure.logging_jsonl import JsonlLogger
from heritage_short.workflow.dag_builder import WorkflowDagBuilder
from heritage_short.workflow.executor import WorkflowExecutor
from heritage_short.workflow.retry import RetryPolicy

STAGES = (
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


def _storyboard() -> Storyboard:
    data = json.loads(Path("tests/fixtures/storyboard_valid.json").read_text(encoding="utf-8"))
    return Storyboard.model_validate(data)


def _executor(tmp_path: Path, runs_jsonl: Path) -> WorkflowExecutor:
    return WorkflowExecutor(
        dag_builder=WorkflowDagBuilder(cache_root=tmp_path / "cache" / "tasks"),
        artifacts_root=tmp_path / "cache" / "artifacts",
        staging_root=tmp_path / "tmp" / "workflow",
        retry_policy=RetryPolicy(max_attempts=1, base_delay_sec=0.0, jitter_ratio=0.0),
        sleep_fn=lambda _sec: None,
        random_fn=lambda: 0.0,
        event_sink=JsonlWorkflowEventSink(JsonlLogger(file_path=runs_jsonl)),
    )


def _handlers() -> dict[str, WorkflowTaskHandler]:
    def _handler(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        out = context.staging_dir / f"{context.task.stage}.json"
        out.write_text("{}", encoding="utf-8")
        metadata: dict[str, object] = {}
        if context.task.stage == "generate_keyframe":
            metadata = {
                "provider": "local-sd15",
                "model_id": "stable-diffusion-v1-5",
                "seed": 1234,
                "parameters": {"steps": 10},
                "latency_ms": 42.0,
                "cost_basis": "local-cpu-free",
                "prompt": "not copied into model_call",
            }
        return WorkflowTaskOutput(output_paths=(out,), metadata=metadata)

    return {stage: _handler for stage in STAGES}


def _model_calls(runs_jsonl: Path) -> list[dict[str, object]]:
    lines = [json.loads(line) for line in runs_jsonl.read_text(encoding="utf-8").splitlines()]
    return [line for line in lines if line.get("event") == "model_call"]


def test_each_executed_task_writes_one_model_call_with_model_seed_latency_cost(
    tmp_path: Path,
) -> None:
    runs_jsonl = tmp_path / "runs.jsonl"
    executor = _executor(tmp_path, runs_jsonl)

    result = executor.execute(
        WorkflowExecutionRequest(storyboard=_storyboard(), task_handlers=_handlers(), run_id="r1")
    )

    assert result.status == "succeeded"
    calls = _model_calls(runs_jsonl)
    assert len(calls) == len(result.task_results)
    for call in calls:
        assert call["status"] == "succeeded"
        assert isinstance(call["wall_ms"], float)
        assert "latency_ms" in call

    keyframes = [c for c in calls if c["stage"] == "generate_keyframe"]
    assert keyframes
    first = keyframes[0]
    assert first["model"] == "stable-diffusion-v1-5"
    assert first["seed"] == 1234
    assert first["parameters"] == {"steps": 10}
    assert first["latency_ms"] == 42.0
    assert first["cost_usd"] == 0.0
    assert first["shot_id"] is not None
    assert "prompt" not in first


def test_cache_hits_write_no_model_call(tmp_path: Path) -> None:
    runs_jsonl = tmp_path / "runs.jsonl"
    executor = _executor(tmp_path, runs_jsonl)
    storyboard = _storyboard()

    executor.execute(
        WorkflowExecutionRequest(storyboard=storyboard, task_handlers=_handlers(), run_id="r1")
    )
    first_count = len(_model_calls(runs_jsonl))

    executor.execute(
        WorkflowExecutionRequest(storyboard=storyboard, task_handlers=_handlers(), run_id="r2")
    )

    assert len(_model_calls(runs_jsonl)) == first_count
