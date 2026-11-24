from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from heritage_short.domain.models import Storyboard


@dataclass(frozen=True)
class WorkflowTask:
    task_id: str
    stage: str
    shot_id: str | None
    dependencies: tuple[str, ...]


@dataclass(frozen=True)
class WorkflowDagPlan:
    tasks: tuple[WorkflowTask, ...]


@dataclass(frozen=True)
class WorkflowTaskCacheDecision:
    task_id: str
    stage: str
    shot_id: str | None
    fingerprint: str
    cache_status: str
    reason: str


@dataclass(frozen=True)
class WorkflowDryRunPlan:
    dag: WorkflowDagPlan
    decisions: tuple[WorkflowTaskCacheDecision, ...]

    @property
    def cache_hits(self) -> int:
        return sum(1 for decision in self.decisions if decision.cache_status == "hit")

    @property
    def cache_misses(self) -> int:
        return sum(1 for decision in self.decisions if decision.cache_status == "miss")


class WorkflowEnginePort(Protocol):
    def build_plan(self, storyboard: Storyboard) -> WorkflowDagPlan:
        ...

    def build_dry_run(self, storyboard: Storyboard) -> WorkflowDryRunPlan:
        ...
