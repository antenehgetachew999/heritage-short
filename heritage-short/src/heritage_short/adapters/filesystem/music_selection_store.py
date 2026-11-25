from __future__ import annotations

import json
import os
from dataclasses import asdict
from pathlib import Path
from typing import Any
from urllib.parse import quote
from uuid import uuid4

from heritage_short.application.ports.music_selection import (
    MusicCandidateSet,
    MusicSelectionStorePort,
    PersistedMusicCandidate,
    PersistedMusicSelection,
)


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
    tmp_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp_path, path)


class FilesystemMusicSelectionStore(MusicSelectionStorePort):
    """Persists music candidates and user selection atomically under runtime_dir/music."""

    def __init__(self, runtime_dir: Path) -> None:
        self.music_root = (runtime_dir / "music").resolve()

    def _project_dir(self, project_id: str) -> Path:
        safe_id = quote(project_id, safe="._-")
        return self.music_root / safe_id

    def save_candidates(self, candidate_set: MusicCandidateSet) -> None:
        path = self._project_dir(candidate_set.project_id) / "candidates.json"
        payload = {
            "project_id": candidate_set.project_id,
            "run_id": candidate_set.run_id,
            "fingerprint": candidate_set.fingerprint,
            "updated_at": candidate_set.updated_at,
            "candidates": [
                {
                    **asdict(c),
                    "limitations": list(c.limitations),
                }
                for c in candidate_set.candidates
            ],
        }
        _atomic_write_json(path, payload)

    def load_candidates(self, project_id: str) -> MusicCandidateSet | None:
        path = self._project_dir(project_id) / "candidates.json"
        if not path.exists():
            return None
        raw = json.loads(path.read_text(encoding="utf-8"))
        candidates = tuple(
            PersistedMusicCandidate(
                candidate_id=str(item["candidate_id"]),
                run_id=str(item["run_id"]),
                task_id=str(item["task_id"]),
                fingerprint=str(item["fingerprint"]),
                audio_path=str(item["audio_path"]),
                audio_format=str(item["audio_format"]),
                duration_sec=float(item["duration_sec"]),
                sample_rate=int(item["sample_rate"]),
                channels=int(item["channels"]),
                provider=str(item["provider"]),
                model=str(item["model"]),
                revision=item.get("revision"),
                seed=item.get("seed"),
                parameters=dict(item.get("parameters", {})),
                status=item["status"],
                validation_status=item["validation_status"],
                created_at=str(item["created_at"]),
                error=item.get("error"),
                limitations=tuple(item.get("limitations", ())),
            )
            for item in raw.get("candidates", [])
        )
        return MusicCandidateSet(
            project_id=str(raw["project_id"]),
            run_id=str(raw["run_id"]),
            fingerprint=str(raw["fingerprint"]),
            updated_at=str(raw["updated_at"]),
            candidates=candidates,
        )

    def save_selection(self, selection: PersistedMusicSelection) -> None:
        path = self._project_dir(selection.project_id) / "selection.json"
        _atomic_write_json(path, asdict(selection))

    def load_selection(self, project_id: str) -> PersistedMusicSelection | None:
        path = self._project_dir(project_id) / "selection.json"
        if not path.exists():
            return None
        raw = json.loads(path.read_text(encoding="utf-8"))
        return PersistedMusicSelection(
            project_id=str(raw["project_id"]),
            candidate_id=str(raw["candidate_id"]),
            selected_at=str(raw["selected_at"]),
            selection_mode=raw["selection_mode"],
            candidates_fingerprint=raw.get("candidates_fingerprint"),
            reason=raw.get("reason"),
        )

    def get_selected_candidate_id(self, project_id: str) -> str | None:
        selection = self.load_selection(project_id)
        return selection.candidate_id if selection is not None else None
