from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from heritage_short.application.ports.workflow_engine import (
    WorkflowErrorCategory,
    WorkflowTaskStateEvent,
    WorkflowTaskStatus,
)

WorkflowRunStatus = Literal["running", "completed", "failed", "interrupted"]


class WorkflowStateError(Exception):
    """Base error for workflow run state persistence and locking."""


class CorruptWorkflowStateError(WorkflowStateError):
    """Raised when a persisted run state file is malformed, outdated, or unsafe."""


class MissingWorkflowStateError(WorkflowStateError):
    """Raised when a requested run_id has no persisted workflow state."""


class ConcurrentRunLockError(WorkflowStateError):
    """Raised when another active execution or resume holds the run lock."""


class ConcurrentCacheAccessError(WorkflowStateError):
    """Raised when global cache invalidation conflicts with an active workflow run."""


@dataclass(frozen=True)
class WorkflowTaskStateRecord:
    task_id: str
    stage: str
    shot_id: str | None
    status: WorkflowTaskStatus
    fingerprint: str | None
    output_bundle_hash: str | None
    output_paths: tuple[str, ...]
    attempts: int
    total_attempts: int
    cache_hit: bool
    prior_status: WorkflowTaskStatus | None = None
    started_at: str | None = None
    updated_at: str | None = None
    error: str | None = None
    error_category: WorkflowErrorCategory | None = None


@dataclass(frozen=True)
class WorkflowRunState:
    schema_version: str
    run_id: str
    storyboard_sha256: str
    status: WorkflowRunStatus
    pid: int | None
    resume_count: int
    full_run: bool
    target_stages: tuple[str, ...] | None
    target_shots: tuple[str, ...] | None
    forced_task_ids: tuple[str, ...]
    created_at: str
    last_resumed_at: str | None
    updated_at: str
    tasks: dict[str, WorkflowTaskStateRecord]


@dataclass(frozen=True)
class WorkflowRunEvent:
    run_id: str
    event: Literal[
        "run_started",
        "run_resumed",
        "run_completed",
        "run_failed",
        "cache_invalidated",
    ]
    status: str
    resumed: bool = False
    resume_count: int = 0
    target_stages: tuple[str, ...] | None = None
    target_shots: tuple[str, ...] | None = None
    details: dict[str, Any] = field(default_factory=dict)


class WorkflowStateStorePort(Protocol):
    def load_run_state(self, run_id: str) -> WorkflowRunState | None:
        ...

    def save_run_state(self, state: WorkflowRunState) -> None:
        ...

    def acquire_run_lock(self, run_id: str) -> AbstractContextManager[None]:
        ...


class WorkflowEventSinkPort(Protocol):
    def emit(self, event: WorkflowRunEvent | WorkflowTaskStateEvent) -> None:
        ...
