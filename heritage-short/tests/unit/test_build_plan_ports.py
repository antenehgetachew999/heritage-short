from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from heritage_short.application.build_plan import PlanBuilder
from heritage_short.application.ports.repositories import RunWorkspacePaths
from heritage_short.application.ports.workflow_engine import (
    WorkflowDagPlan,
    WorkflowDryRunPlan,
    WorkflowDryRunRequest,
    WorkflowExecutionRequest,
    WorkflowExecutionResult,
    WorkflowInvalidationRequest,
    WorkflowInvalidationResult,
    WorkflowTask,
    WorkflowTaskCacheDecision,
)
from heritage_short.domain.models import ArtifactMetadata, RunManifest, Storyboard


@dataclass
class FakeRunRepository:
    base_dir: Path

    def create_plan_manifest(self, storyboard_path: Path, schema_version: str) -> RunManifest:
        return RunManifest(
            run_id="plan_test",
            mode="plan",
            storyboard_path=storyboard_path,
            storyboard_sha256="abc123",
            schema_version=schema_version,
            created_at=datetime.now(UTC),
            status="created",
        )

    def create_run_manifest(self, storyboard_path: Path, schema_version: str) -> RunManifest:
        return self.create_plan_manifest(
            storyboard_path=storyboard_path,
            schema_version=schema_version,
        )

    def get_manifest_path(self, run_id: str) -> Path:
        return self.base_dir / run_id / "manifest.json"

    def write_manifest(self, manifest: RunManifest) -> Path:
        return self.get_manifest_path(manifest.run_id)

    def prepare_run_workspace(self, run_id: str) -> RunWorkspacePaths:
        run_dir = self.base_dir / run_id
        return RunWorkspacePaths(
            narration_dir=run_dir / "narration",
            subtitles_dir=run_dir / "subtitles",
            output_dir=run_dir / "outputs",
            visuals_dir=run_dir / "visuals",
            music_dir=run_dir / "music",
        )

    def write_run_summary(self, run_id: str, summary: dict[str, Any]) -> Path:
        del summary
        return self.base_dir / run_id / "run_summary.json"

    def persist_storyboard_draft(
        self,
        storyboard_payload: dict,
        generation_event: dict,
        story_input: str,
    ) -> tuple[Path, Path]:
        del storyboard_payload, generation_event, story_input
        return Path("storyboard.json"), Path("draft_state.json")

    def read_storyboard_draft_state(self, storyboard_path: Path) -> dict[str, Any] | None:
        del storyboard_path
        return None

    def approve_storyboard_draft(self, storyboard_path: Path) -> Path:
        del storyboard_path
        return Path("draft_state.json")

    def assert_storyboard_approved_for_film(self, storyboard_path: Path) -> None:
        del storyboard_path
        return None


class FakeArtifactRepository:
    def __init__(self) -> None:
        self.calls: list[tuple[str, list[ArtifactMetadata]]] = []

    def write_planned_artifacts(self, run_id: str, artifacts: list[ArtifactMetadata]) -> Path:
        self.calls.append((run_id, artifacts))
        return Path("pipeline-data/runs") / run_id / "planned_artifacts.json"

    def write_run_artifacts(self, run_id: str, artifacts: list[ArtifactMetadata]) -> Path:
        self.calls.append((run_id, artifacts))
        return Path("pipeline-data/runs") / run_id / "artifacts.json"


class FakeWorkflowEngine:
    def build_plan(self, storyboard: Storyboard) -> WorkflowDagPlan:
        return WorkflowDagPlan(
            tasks=(
                WorkflowTask(
                    task_id="global.validate_storyboard",
                    stage="validate_storyboard",
                    shot_id=None,
                    dependencies=(),
                ),
            )
        )

    def build_dry_run(
        self,
        storyboard: Storyboard,
        request: WorkflowDryRunRequest | None = None,
    ) -> WorkflowDryRunPlan:
        del request
        dag = self.build_plan(storyboard)
        decisions = (
            WorkflowTaskCacheDecision(
                task_id="global.validate_storyboard",
                stage="validate_storyboard",
                shot_id=None,
                fingerprint="abc",
                cache_status="miss",
                reason="missing_cache",
            ),
        )
        return WorkflowDryRunPlan(dag=dag, decisions=decisions)

    def execute(self, request: WorkflowExecutionRequest) -> WorkflowExecutionResult:
        return WorkflowExecutionResult(
            run_id=request.run_id or "exec_test",
            status="succeeded",
            task_results=(),
        )

    def invalidate(self, request: WorkflowInvalidationRequest) -> WorkflowInvalidationResult:
        del request
        return WorkflowInvalidationResult(
            invalidated_task_ids=(),
            removed_cache_entries=0,
            removed_artifact_paths=(),
        )


def _storyboard() -> Storyboard:
    return Storyboard.model_validate(
        {
            "schema_version": "1.0.0",
            "project": {
                "project_id": "proj",
                "title": "title",
                "language": "en",
                "intended_audience": "family",
                "creative_intent": "intent",
                "target_duration_sec": 60,
            },
            "global_style": {"visual_style": "warm", "continuity_notes": "stable"},
            "characters": [],
            "shots": [
                {
                    "shot_id": "shot_001",
                    "sequence": 1,
                    "intended_duration_sec": 10,
                    "narrative_purpose": "intro",
                    "visual_description": "wide",
                    "image_prompt": "prompt",
                    "motion_prompt": "motion",
                    "narration_text": "text",
                    "music_cue": None,
                    "negative_prompt": None,
                    "overrides": {},
                }
            ],
            "music": {
                "mode": "instrumental",
                "mood": "reflective",
                "style": "acoustic",
                "instruments": [],
                "tempo_bpm": None,
                "key": None,
                "target_duration_sec": 60,
                "lyrics": None,
            },
            "narration": {
                "language": "en",
                "voice": "voice",
                "style_instructions": "clear",
                "pronunciation_notes": None,
            },
            "subtitles": {"english_strategy": "provided", "english_subtitles": []},
            "end_card": {"text": "AI assisted"},
            "outputs": {
                "formats": [
                    {"name": "vertical", "aspect_ratio": "9:16", "resolution": "1080x1920"}
                ]
            },
            "generation": {"draft_mode": True, "notes": None},
        }
    )


def test_plan_builder_uses_repository_ports() -> None:
    run_repo = FakeRunRepository(base_dir=Path("pipeline-data/runs"))
    artifact_repo = FakeArtifactRepository()
    workflow_engine = FakeWorkflowEngine()
    planner = PlanBuilder(
        run_repository=run_repo,
        artifact_repository=artifact_repo,
        workflow_engine=workflow_engine,
    )

    output = planner.build(_storyboard(), Path("storyboard.json"))

    assert output.run_id == "plan_test"
    assert output.provider_calls == 0
    assert output.cache_hits == 0
    assert output.cache_misses == 1
    assert artifact_repo.calls
