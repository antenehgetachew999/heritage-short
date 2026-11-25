from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from heritage_short.domain.models import Storyboard

WorkflowTaskStatus = Literal[
    "pending",
    "running",
    "succeeded",
    "cached",
    "failed",
    "skipped",
    "excluded",
]
WorkflowErrorCategory = Literal["transient", "permanent"]
WorkflowTaskInclusion = Literal["target", "dependency", "excluded"]
WorkflowDryRunAction = Literal["reuse_cache", "execute", "skip_excluded"]


class WorkflowTaskError(Exception):
    """Base provider-neutral exception for workflow task execution failures."""

    def __init__(self, message: str, *, error_code: str | None = None) -> None:
        super().__init__(message)
        self.error_code = error_code


class TransientTaskError(WorkflowTaskError):
    """Error indicating a retryable transient failure."""

    def __init__(
        self,
        message: str,
        *,
        retry_after_sec: float | None = None,
        error_code: str | None = None,
    ) -> None:
        super().__init__(message, error_code=error_code)
        self.retry_after_sec = retry_after_sec


class PermanentTaskError(WorkflowTaskError):
    """Error indicating a non-retryable permanent failure."""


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
    fingerprint: str | None
    cache_status: str
    reason: str
    inclusion: WorkflowTaskInclusion = "target"
    action: WorkflowDryRunAction = "execute"


@dataclass(frozen=True)
class WorkflowDryRunRequest:
    target_stages: Sequence[str] | None = None
    target_shots: Sequence[str] | None = None
    full_run: bool | None = None
    force: bool = False
    force_stages: Sequence[str] = ()
    force_shots: Sequence[str] = ()
    force_task_ids: Sequence[str] = ()
    resume_run_id: str | None = None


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

    @property
    def forced_count(self) -> int:
        return sum(1 for decision in self.decisions if decision.cache_status == "forced")

    @property
    def excluded_count(self) -> int:
        return sum(1 for decision in self.decisions if decision.inclusion == "excluded")

    @property
    def targets_count(self) -> int:
        return sum(1 for decision in self.decisions if decision.inclusion == "target")

    @property
    def dependencies_count(self) -> int:
        return sum(1 for decision in self.decisions if decision.inclusion == "dependency")

    @property
    def resume_rerun_count(self) -> int:
        return sum(
            1
            for decision in self.decisions
            if decision.action == "execute" and decision.reason.startswith("resume_")
        )


@dataclass(frozen=True)
class WorkflowInvalidationRequest:
    storyboard: Storyboard | None = None
    task_ids: Sequence[str] | None = None
    target_stages: Sequence[str] | None = None
    target_shots: Sequence[str] | None = None
    fingerprint: str | None = None
    cascade_downstream: bool = True


@dataclass(frozen=True)
class WorkflowInvalidationResult:
    invalidated_task_ids: tuple[str, ...]
    removed_cache_entries: int
    removed_artifact_paths: tuple[Path, ...]


@dataclass(frozen=True)
class WorkflowTaskContext:
    run_id: str
    storyboard: Storyboard
    task: WorkflowTask
    fingerprint: str
    attempt: int
    staging_dir: Path
    upstream_artifacts: Mapping[str, tuple[Path, ...]]
    upstream_hashes: Mapping[str, str]


@dataclass(frozen=True)
class WorkflowTaskOutput:
    output_paths: tuple[Path, ...]
    metadata: dict[str, Any] = field(default_factory=dict)
    input_summary: dict[str, Any] = field(default_factory=dict)


class WorkflowTaskHandler(Protocol):
    def __call__(self, context: WorkflowTaskContext) -> WorkflowTaskOutput:
        ...


@dataclass(frozen=True)
class WorkflowTaskStateEvent:
    run_id: str
    task_id: str
    stage: str
    shot_id: str | None
    status: WorkflowTaskStatus
    attempt: int = 0
    fingerprint: str | None = None
    cache_hit: bool = False
    reason: str | None = None
    error: str | None = None
    error_category: WorkflowErrorCategory | None = None


@dataclass(frozen=True)
class WorkflowExecutionRequest:
    storyboard: Storyboard
    task_handlers: Mapping[str, WorkflowTaskHandler]
    run_id: str | None = None
    max_concurrency: int | None = None
    max_attempts: int | None = None
    on_task_state_change: Callable[[WorkflowTaskStateEvent], None] | None = None
    target_stages: Sequence[str] | None = None
    target_shots: Sequence[str] | None = None
    full_run: bool | None = None
    force: bool = False
    force_stages: Sequence[str] = ()
    force_shots: Sequence[str] = ()
    force_task_ids: Sequence[str] = ()
    resume_run_id: str | None = None


@dataclass(frozen=True)
class WorkflowTaskExecutionRecord:
    task_id: str
    stage: str
    shot_id: str | None
    status: WorkflowTaskStatus
    fingerprint: str | None
    output_bundle_hash: str | None
    output_paths: tuple[Path, ...]
    attempts: int
    cache_hit: bool
    error: str | None = None
    error_category: WorkflowErrorCategory | None = None
    reason: str | None = None


@dataclass(frozen=True)
class WorkflowExecutionResult:
    run_id: str
    status: Literal["succeeded", "failed"]
    task_results: tuple[WorkflowTaskExecutionRecord, ...]
    resumed: bool = False
    warnings: tuple[str, ...] = ()

    @property
    def succeeded_count(self) -> int:
        return sum(1 for item in self.task_results if item.status == "succeeded")

    @property
    def cached_count(self) -> int:
        return sum(1 for item in self.task_results if item.status == "cached")

    @property
    def failed_count(self) -> int:
        return sum(1 for item in self.task_results if item.status == "failed")

    @property
    def skipped_count(self) -> int:
        return sum(1 for item in self.task_results if item.status == "skipped")

    @property
    def excluded_count(self) -> int:
        return sum(1 for item in self.task_results if item.status == "excluded")

    @property
    def failed_tasks(self) -> tuple[str, ...]:
        return tuple(item.task_id for item in self.task_results if item.status == "failed")

    def get_task(self, task_id: str) -> WorkflowTaskExecutionRecord | None:
        return next((item for item in self.task_results if item.task_id == task_id), None)


class WorkflowEnginePort(Protocol):
    def build_plan(self, storyboard: Storyboard) -> WorkflowDagPlan:
        ...

    def build_dry_run(
        self,
        storyboard: Storyboard,
        request: WorkflowDryRunRequest | None = None,
    ) -> WorkflowDryRunPlan:
        ...

    def execute(self, request: WorkflowExecutionRequest) -> WorkflowExecutionResult:
        ...

    def invalidate(self, request: WorkflowInvalidationRequest) -> WorkflowInvalidationResult:
        ...
