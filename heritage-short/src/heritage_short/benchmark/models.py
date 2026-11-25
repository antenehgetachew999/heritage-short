from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

BenchmarkStage = Literal[
    "generate_keyframe",
    "generate_motion_video",
    "generate_music_candidates",
]


@dataclass(frozen=True)
class BenchmarkCaseSpec:
    case_id: str
    stage: BenchmarkStage
    label: str
    provider_key: str
    shot_id: str | None = None
    seed: int = 42
    draft_mode: bool = True
    comparability_note: str | None = None


@dataclass(frozen=True)
class BenchmarkScenarioSpec:
    scenario_id: str
    title: str
    stage: BenchmarkStage
    shot_id: str | None
    cases: tuple[BenchmarkCaseSpec, ...]
    comparability_notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class BenchmarkOperationalRecord:
    case_id: str
    scenario_id: str
    stage: BenchmarkStage
    provider_key: str
    provider: str
    model: str
    revision: str | None
    status: Literal["succeeded", "failed"]
    cache_status: Literal["hit", "miss"]
    latency_ms: int
    measured_latency: bool
    cost_basis: str
    estimated_cost_usd: float | None
    artifact_filename: str | None
    artifact_sha256: str | None
    error: str | None = None
    parameters: dict[str, Any] = field(default_factory=dict)
    comparability_note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "scenario_id": self.scenario_id,
            "stage": self.stage,
            "provider_key": self.provider_key,
            "provider": self.provider,
            "model": self.model,
            "revision": self.revision,
            "status": self.status,
            "cache_status": self.cache_status,
            "latency_ms": self.latency_ms,
            "measured_latency": self.measured_latency,
            "cost_basis": self.cost_basis,
            "estimated_cost_usd": self.estimated_cost_usd,
            "artifact_filename": self.artifact_filename,
            "artifact_sha256": self.artifact_sha256,
            "error": self.error,
            "parameters": self.parameters,
            "comparability_note": self.comparability_note,
        }


@dataclass(frozen=True)
class BlindOptionEntry:
    option_label: str
    artifact_filename: str
    stage: BenchmarkStage


@dataclass(frozen=True)
class BlindScenarioPack:
    scenario_id: str
    title: str
    stage: BenchmarkStage
    options: tuple[BlindOptionEntry, ...]


@dataclass(frozen=True)
class HumanReviewEntry:
    reviewer_id: str
    scenario_id: str
    preferred_option: str
    comment: str
    recorded_at: str

    def to_dict(self) -> dict[str, str]:
        return {
            "reviewer_id": self.reviewer_id,
            "scenario_id": self.scenario_id,
            "preferred_option": self.preferred_option,
            "comment": self.comment,
            "recorded_at": self.recorded_at,
        }
