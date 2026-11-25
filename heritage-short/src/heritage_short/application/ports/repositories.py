from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from heritage_short.domain.models import ArtifactMetadata, RunManifest


@dataclass(frozen=True)
class RunWorkspacePaths:
    narration_dir: Path
    subtitles_dir: Path
    output_dir: Path
    visuals_dir: Path
    music_dir: Path


class RunRepositoryPort(Protocol):
    def create_plan_manifest(self, storyboard_path: Path, schema_version: str) -> RunManifest:
        ...

    def create_run_manifest(self, storyboard_path: Path, schema_version: str) -> RunManifest:
        ...

    def get_manifest_path(self, run_id: str) -> Path:
        ...

    def write_manifest(self, manifest: RunManifest) -> Path:
        ...

    def prepare_run_workspace(self, run_id: str) -> RunWorkspacePaths:
        ...

    def write_run_summary(self, run_id: str, summary: dict[str, Any]) -> Path:
        ...

    def persist_storyboard_draft(
        self,
        storyboard_payload: dict,
        generation_event: dict,
        story_input: str,
    ) -> tuple[Path, Path]:
        ...

    def read_storyboard_draft_state(self, storyboard_path: Path) -> dict | None:
        ...

    def approve_storyboard_draft(self, storyboard_path: Path) -> Path:
        ...

    def assert_storyboard_approved_for_film(self, storyboard_path: Path) -> None:
        ...


class ArtifactRepositoryPort(Protocol):
    def write_planned_artifacts(self, run_id: str, artifacts: list[ArtifactMetadata]) -> Path:
        ...

    def write_run_artifacts(self, run_id: str, artifacts: list[ArtifactMetadata]) -> Path:
        ...
