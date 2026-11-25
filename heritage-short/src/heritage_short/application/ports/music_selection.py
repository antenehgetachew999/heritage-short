from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol


@dataclass(frozen=True)
class PersistedMusicCandidate:
    candidate_id: str
    run_id: str
    task_id: str
    fingerprint: str
    audio_path: str
    audio_format: str
    duration_sec: float
    sample_rate: int
    channels: int
    provider: str
    model: str
    revision: str | None
    seed: int | None
    parameters: dict[str, Any]
    status: Literal["succeeded", "failed"]
    validation_status: Literal["valid", "invalid", "not_validated"]
    created_at: str
    error: str | None = None
    limitations: tuple[str, ...] = ()

    @property
    def is_usable(self) -> bool:
        return self.status == "succeeded" and self.validation_status == "valid"


@dataclass(frozen=True)
class PersistedMusicSelection:
    project_id: str
    candidate_id: str
    selected_at: str
    selection_mode: Literal["explicit_cli", "deterministic_default_first_valid"]
    candidates_fingerprint: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class MusicCandidateSet:
    project_id: str
    run_id: str
    fingerprint: str
    updated_at: str
    candidates: tuple[PersistedMusicCandidate, ...] = field(default_factory=tuple)


class MusicSelectionStorePort(Protocol):
    def save_candidates(self, candidate_set: MusicCandidateSet) -> None:
        ...

    def load_candidates(self, project_id: str) -> MusicCandidateSet | None:
        ...

    def save_selection(self, selection: PersistedMusicSelection) -> None:
        ...

    def load_selection(self, project_id: str) -> PersistedMusicSelection | None:
        ...

    def get_selected_candidate_id(self, project_id: str) -> str | None:
        ...
