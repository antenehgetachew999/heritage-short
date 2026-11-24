from __future__ import annotations

import json
from pathlib import Path

from heritage_short.domain.models import ArtifactMetadata


class ArtifactRepository:
    def __init__(self, runtime_dir: Path) -> None:
        self.runtime_dir = runtime_dir

    def write_planned_artifacts(self, run_id: str, artifacts: list[ArtifactMetadata]) -> Path:
        run_dir = self.runtime_dir / "runs" / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        target = run_dir / "planned_artifacts.json"
        payload = [item.model_dump(mode="json") for item in artifacts]
        self._atomic_write_json(target, payload)
        return target

    def write_run_artifacts(self, run_id: str, artifacts: list[ArtifactMetadata]) -> Path:
        run_dir = self.runtime_dir / "runs" / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        target = run_dir / "artifacts.json"
        payload = [item.model_dump(mode="json") for item in artifacts]
        self._atomic_write_json(target, payload)
        return target

    def _atomic_write_json(self, path: Path, payload: list[dict]) -> None:
        temp_path = path.with_suffix(path.suffix + ".tmp")
        temp_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        temp_path.replace(path)
