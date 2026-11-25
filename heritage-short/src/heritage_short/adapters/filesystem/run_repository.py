from __future__ import annotations

import json
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal, cast
from uuid import uuid4

from heritage_short.application.ports.repositories import RunWorkspacePaths
from heritage_short.domain.models import RunManifest


class RunRepository:
    def __init__(self, runtime_dir: Path) -> None:
        self.runtime_dir = runtime_dir
        self.runs_dir = runtime_dir / "runs"
        self.drafts_dir = runtime_dir / "drafts"
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.drafts_dir.mkdir(parents=True, exist_ok=True)

    def create_plan_manifest(self, storyboard_path: Path, schema_version: str) -> RunManifest:
        return self._create_manifest(
            mode="plan",
            storyboard_path=storyboard_path,
            schema_version=schema_version,
        )

    def create_run_manifest(self, storyboard_path: Path, schema_version: str) -> RunManifest:
        return self._create_manifest(
            mode="run",
            storyboard_path=storyboard_path,
            schema_version=schema_version,
        )

    def get_manifest_path(self, run_id: str) -> Path:
        return self.runs_dir / run_id / "manifest.json"

    def write_manifest(self, manifest: RunManifest) -> Path:
        run_dir = self.runs_dir / manifest.run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = run_dir / "manifest.json"
        self._atomic_write_json(manifest_path, manifest.model_dump(mode="json"))
        return manifest_path

    def prepare_run_workspace(self, run_id: str) -> RunWorkspacePaths:
        run_dir = self.runs_dir / run_id
        narration_dir = run_dir / "narration"
        subtitles_dir = run_dir / "subtitles"
        output_dir = run_dir / "outputs"
        visuals_dir = run_dir / "visuals"
        music_dir = run_dir / "music"
        for directory in (narration_dir, subtitles_dir, output_dir, visuals_dir, music_dir):
            directory.mkdir(parents=True, exist_ok=True)
        return RunWorkspacePaths(
            narration_dir=narration_dir,
            subtitles_dir=subtitles_dir,
            output_dir=output_dir,
            visuals_dir=visuals_dir,
            music_dir=music_dir,
        )

    def write_run_summary(self, run_id: str, summary: dict[str, Any]) -> Path:
        run_dir = self.runs_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        summary_path = run_dir / "run_summary.json"
        self._atomic_write_json(summary_path, summary)
        return summary_path

    def persist_storyboard_draft(
        self,
        storyboard_payload: dict,
        generation_event: dict,
        story_input: str,
    ) -> tuple[Path, Path]:
        draft_id = f"draft_{uuid4().hex}"
        draft_dir = self.drafts_dir / draft_id
        draft_dir.mkdir(parents=True, exist_ok=False)

        storyboard_path = draft_dir / "storyboard.json"
        state_path = draft_dir / "draft_state.json"

        self._atomic_write_json(storyboard_path, storyboard_payload)
        state_payload = {
            "draft_id": draft_id,
            "status": "draft",
            "approved": False,
            "approved_at": None,
            "created_at": datetime.now(UTC).isoformat(),
            "story_input": story_input,
            "storyboard_path": str(storyboard_path),
            "generation_event": generation_event,
        }
        self._atomic_write_json(state_path, state_payload)
        return storyboard_path, state_path

    def read_storyboard_draft_state(self, storyboard_path: Path) -> dict | None:
        state_path = self._draft_state_path(storyboard_path)
        if not state_path.exists():
            return None
        payload = json.loads(state_path.read_text(encoding="utf-8"))
        return cast(dict[str, Any], payload)

    def approve_storyboard_draft(self, storyboard_path: Path) -> Path:
        state_path = self._draft_state_path(storyboard_path)
        if not state_path.exists():
            raise FileNotFoundError(f"No draft state found for storyboard: {storyboard_path}")
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["approved"] = True
        state["status"] = "approved"
        state["approved_at"] = datetime.now(UTC).isoformat()
        self._atomic_write_json(state_path, state)
        return state_path

    def assert_storyboard_approved_for_film(self, storyboard_path: Path) -> None:
        resolved = storyboard_path.resolve()
        drafts_root = self.drafts_dir.resolve()
        try:
            within_drafts = resolved.is_relative_to(drafts_root)
        except AttributeError:
            within_drafts = str(resolved).startswith(str(drafts_root))

        if not within_drafts:
            return

        state = self.read_storyboard_draft_state(storyboard_path)
        if state is None:
            raise RuntimeError(
                "Storyboard draft is missing approval state. "
                "Run draft approval before film generation."
            )
        if not state.get("approved"):
            raise RuntimeError(
                "Storyboard draft is not approved. Run approval before film generation."
            )

    def _atomic_write_json(self, path: Path, payload: dict) -> None:
        temp_path = path.with_suffix(path.suffix + ".tmp")
        temp_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        temp_path.replace(path)

    @staticmethod
    def _draft_state_path(storyboard_path: Path) -> Path:
        return storyboard_path.parent / "draft_state.json"

    def _create_manifest(
        self,
        mode: Literal["plan", "run"],
        storyboard_path: Path,
        schema_version: str,
    ) -> RunManifest:
        run_id = f"{mode}_{uuid4().hex}"
        run_dir = self.runs_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=False)

        content = storyboard_path.read_bytes()
        manifest = RunManifest(
            run_id=run_id,
            mode=mode,
            storyboard_path=storyboard_path,
            storyboard_sha256=sha256(content).hexdigest(),
            schema_version=schema_version,
            created_at=datetime.now(UTC),
            status="created",
        )
        self.write_manifest(manifest)
        return manifest
