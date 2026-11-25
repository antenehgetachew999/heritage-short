from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol


@dataclass(frozen=True)
class MusicGenerationRequest:
    project_id: str
    mode: Literal["instrumental", "song"]
    mood: str
    style: str
    target_duration_sec: float
    output_dir: Path
    instruments: tuple[str, ...] = ()
    tempo_bpm: int | None = None
    key: str | None = None
    lyrics: str | None = None
    shot_music_cues: tuple[tuple[str, str], ...] = ()
    candidate_count: int = 3
    seed: int | None = 42


@dataclass(frozen=True)
class MusicCandidateResult:
    candidate_id: str
    audio_path: Path
    audio_format: str
    duration_sec: float
    sample_rate: int
    channels: int
    seed: int | None
    provider: str
    model: str
    revision: str | None
    parameters: dict[str, Any] = field(default_factory=dict)
    status: Literal["succeeded", "failed"] = "succeeded"
    validation_status: Literal["valid", "invalid", "not_validated"] = "not_validated"
    error: str | None = None
    limitations: tuple[str, ...] = ()


@dataclass(frozen=True)
class MusicGenerationResult:
    candidates: tuple[MusicCandidateResult, ...]
    provider: str
    model: str
    revision: str | None
    latency_ms: int = 0
    cost_basis: str = "not-applicable"


class MusicGeneratorPort(Protocol):
    def generate_candidates(self, request: MusicGenerationRequest) -> MusicGenerationResult:
        ...

    def release(self) -> None:
        ...
