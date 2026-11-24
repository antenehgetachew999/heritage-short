from __future__ import annotations

from pathlib import Path
from typing import Protocol

from heritage_short.domain.models import ArtifactMetadata, RunManifest


class RunRepositoryPort(Protocol):
    runs_dir: Path
    drafts_dir: Path

    def create_plan_manifest(self, storyboard_path: Path, schema_version: str) -> RunManifest:
        ...

    def create_run_manifest(self, storyboard_path: Path, schema_version: str) -> RunManifest:
        ...

    def write_manifest(self, manifest: RunManifest) -> Path:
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
