from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from heritage_short.application.ports.repositories import ArtifactRepositoryPort, RunRepositoryPort
from heritage_short.application.ports.workflow_engine import (
    WorkflowDryRunRequest,
    WorkflowEnginePort,
)
from heritage_short.domain.models import ArtifactMetadata, Storyboard


@dataclass(frozen=True)
class PlanOutput:
    run_id: str
    mode: str
    task_count: int
    planned_artifacts_count: int
    provider_calls: int
    cache_hits: int
    cache_misses: int
    task_cache_decisions: tuple[dict[str, Any], ...]
    run_manifest_path: Path
    planned_artifacts_path: Path
    created_at: str
    forced_count: int = 0
    excluded_count: int = 0
    targets_count: int = 0
    dependencies_count: int = 0
    resume_rerun_count: int = 0

    def to_display_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "mode": self.mode,
            "task_count": self.task_count,
            "planned_artifacts_count": self.planned_artifacts_count,
            "provider_calls": self.provider_calls,
            "cache_hits": self.cache_hits,
            "cache_misses": self.cache_misses,
            "forced_count": self.forced_count,
            "excluded_count": self.excluded_count,
            "targets_count": self.targets_count,
            "dependencies_count": self.dependencies_count,
            "resume_rerun_count": self.resume_rerun_count,
            "task_cache_decisions": list(self.task_cache_decisions),
            "run_manifest_path": str(self.run_manifest_path),
            "planned_artifacts_path": str(self.planned_artifacts_path),
            "created_at": self.created_at,
        }


class PlanBuilder:
    def __init__(
        self,
        run_repository: RunRepositoryPort,
        artifact_repository: ArtifactRepositoryPort,
        workflow_engine: WorkflowEnginePort,
    ) -> None:
        self.run_repository = run_repository
        self.artifact_repository = artifact_repository
        self.workflow_engine = workflow_engine

    def build(
        self,
        storyboard: Storyboard,
        storyboard_path: Path,
        dry_run_request: WorkflowDryRunRequest | None = None,
    ) -> PlanOutput:
        dry_run = self.workflow_engine.build_dry_run(storyboard, request=dry_run_request)
        manifest = self.run_repository.create_plan_manifest(
            storyboard_path=storyboard_path,
            schema_version=storyboard.schema_version,
        )

        planned_artifacts = self._build_planned_artifacts(storyboard)
        planned_path = self.artifact_repository.write_planned_artifacts(
            run_id=manifest.run_id,
            artifacts=planned_artifacts,
        )
        manifest_path = self.run_repository.get_manifest_path(manifest.run_id)

        decision_payload = tuple(
            {
                "task_id": decision.task_id,
                "stage": decision.stage,
                "shot_id": decision.shot_id,
                "fingerprint": decision.fingerprint,
                "cache_status": decision.cache_status,
                "reason": decision.reason,
                "inclusion": decision.inclusion,
                "action": decision.action,
            }
            for decision in dry_run.decisions
        )

        return PlanOutput(
            run_id=manifest.run_id,
            mode=manifest.mode,
            task_count=len(dry_run.dag.tasks),
            planned_artifacts_count=len(planned_artifacts),
            provider_calls=0,
            cache_hits=dry_run.cache_hits,
            cache_misses=dry_run.cache_misses,
            forced_count=dry_run.forced_count,
            excluded_count=dry_run.excluded_count,
            targets_count=dry_run.targets_count,
            dependencies_count=dry_run.dependencies_count,
            resume_rerun_count=dry_run.resume_rerun_count,
            task_cache_decisions=decision_payload,
            run_manifest_path=manifest_path,
            planned_artifacts_path=planned_path,
            created_at=datetime.now(UTC).isoformat(),
        )

    @staticmethod
    def _build_planned_artifacts(storyboard: Storyboard) -> list[ArtifactMetadata]:
        now = datetime.now(UTC)
        artifacts: list[ArtifactMetadata] = [
            ArtifactMetadata(
                artifact_id="storyboard_validation_report",
                kind="validation_report",
                planned=True,
                created_at=now,
                metadata={"schema_version": storyboard.schema_version},
            )
        ]
        for shot in storyboard.shots:
            artifacts.append(
                ArtifactMetadata(
                    artifact_id=f"{shot.shot_id}_planned_visual",
                    kind="planned_visual",
                    shot_id=shot.shot_id,
                    planned=True,
                    created_at=now,
                    metadata={"sequence": shot.sequence},
                )
            )
        artifacts.append(
            ArtifactMetadata(
                artifact_id="final_assembly_plan",
                kind="planned_final_assembly",
                planned=True,
                created_at=now,
                metadata={"formats": [fmt.aspect_ratio for fmt in storyboard.outputs.formats]},
            )
        )
        return artifacts
