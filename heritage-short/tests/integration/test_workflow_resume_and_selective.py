from __future__ import annotations

import json
from pathlib import Path

from _pytest.monkeypatch import MonkeyPatch
from typer.testing import CliRunner

from heritage_short.application.ports.workflow_engine import (
    PermanentTaskError,
    WorkflowExecutionRequest,
    WorkflowTaskContext,
    WorkflowTaskHandler,
    WorkflowTaskOutput,
)
from heritage_short.bootstrap.wiring import build_services
from heritage_short.domain.models import Storyboard
from heritage_short.interfaces.cli.app import app

runner = CliRunner()


def _env(tmp_path: Path) -> dict[str, str]:
    return {
        "HERITAGE_SHORT_RUNTIME_DIR": str(tmp_path / "pipeline-data"),
        "HERITAGE_SHORT_RUNS_JSONL": str(tmp_path / "runs.jsonl"),
        "HERITAGE_SHORT_SCHEMA_PATH": str(Path("schema/storyboard.schema.json").resolve()),
    }


def _load_storyboard() -> Storyboard:
    data = json.loads(Path("tests/fixtures/storyboard_valid.json").read_text(encoding="utf-8"))
    return Storyboard.model_validate(data)


def _handlers(calls: list[str], fail_shot1: bool = False) -> dict[str, WorkflowTaskHandler]:
    def _fn(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        calls.append(context.task.task_id)
        if fail_shot1 and context.task.task_id == "shot.shot_001.generate_keyframe":
            raise PermanentTaskError("simulated interruption failure")
        out = context.staging_dir / f"{context.task.stage}.txt"
        out.write_text(f"{context.task.task_id}:{context.fingerprint}", encoding="utf-8")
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


def test_cli_plan_supports_selective_and_forced_dry_run_without_mutating_state(
    tmp_path: Path,
) -> None:
    env = _env(tmp_path)
    result = runner.invoke(
        app,
        [
            "plan",
            "tests/fixtures/storyboard_valid.json",
            "--shot",
            "shot_001",
            "--stage",
            "generate_keyframe",
            "--force",
        ],
        env=env,
    )
    assert result.exit_code == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["provider_calls"] == 0
    assert payload["targets_count"] == 1
    assert payload["dependencies_count"] == 2
    assert payload["excluded_count"] == 11
    assert payload["forced_count"] == 1
    assert not list((tmp_path / "pipeline-data" / "workflow_state").glob("*/state.json"))


def test_wired_workflow_resume_target_expansion_and_jsonl_events(
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
) -> None:
    for key, val in _env(tmp_path).items():
        monkeypatch.setenv(key, val)
    services = build_services(project_root=Path.cwd())
    storyboard = _load_storyboard()

    calls_1: list[str] = []
    first = services.workflow_engine.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=_handlers(calls_1, fail_shot1=True),
            run_id="e2e_inc4_run",
            target_shots=("shot_001",),
        )
    )
    assert first.status == "failed"
    assert first.excluded_count == 8

    # Resume with expanded full targets -> shot_001 recovers, shot_002 + music + assembly run.
    calls_2: list[str] = []
    resumed = services.workflow_engine.execute(
        WorkflowExecutionRequest(
            storyboard=storyboard,
            task_handlers=_handlers(calls_2, fail_shot1=False),
            resume_run_id="e2e_inc4_run",
            full_run=True,
        )
    )
    assert resumed.run_id == "e2e_inc4_run"
    assert resumed.resumed is True
    assert resumed.status == "succeeded"
    assert "shot.shot_001.generate_narration" not in calls_2
    assert "shot.shot_001.generate_keyframe" in calls_2
    assert "shot.shot_002.generate_keyframe" in calls_2
    assert "global.assemble_final" in calls_2

    log_lines = (tmp_path / "runs.jsonl").read_text(encoding="utf-8").splitlines()
    events = [json.loads(line)["event"] for line in log_lines]
    assert "run_started" in events
    assert "run_failed" in events
    assert "run_resumed" in events
    assert "run_completed" in events
