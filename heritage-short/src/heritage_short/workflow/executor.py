from __future__ import annotations

import hashlib
import json
import os
import random
import shutil
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from graphlib import TopologicalSorter
from pathlib import Path
from typing import Literal
from urllib.parse import quote
from uuid import uuid4

from heritage_short.application.ports.workflow_engine import (
    PermanentTaskError,
    WorkflowDagPlan,
    WorkflowDryRunPlan,
    WorkflowDryRunRequest,
    WorkflowEnginePort,
    WorkflowErrorCategory,
    WorkflowExecutionRequest,
    WorkflowExecutionResult,
    WorkflowInvalidationRequest,
    WorkflowInvalidationResult,
    WorkflowTask,
    WorkflowTaskContext,
    WorkflowTaskExecutionRecord,
    WorkflowTaskHandler,
    WorkflowTaskOutput,
    WorkflowTaskStateEvent,
    WorkflowTaskStatus,
)
from heritage_short.application.ports.workflow_state import (
    MissingWorkflowStateError,
    WorkflowEventSinkPort,
    WorkflowRunEvent,
    WorkflowRunState,
    WorkflowStateStorePort,
    WorkflowTaskStateRecord,
)
from heritage_short.domain.models import Storyboard
from heritage_short.workflow.cache import WorkflowCacheManifest, WorkflowCacheStore
from heritage_short.workflow.dag_builder import TargetSelection, WorkflowDagBuilder
from heritage_short.workflow.fingerprint import WorkflowFingerprintResult
from heritage_short.workflow.retry import RetryPolicy, execute_with_retry

_PUBLICATION_LOCKS_GUARD = threading.Lock()
_PUBLICATION_LOCKS: dict[tuple[str, str, str], threading.Lock] = {}


def _get_publication_lock(cache_root: Path, task_id: str, fingerprint: str) -> threading.Lock:
    """Return an in-process lock scoped to (cache_root, task_id, fingerprint)."""
    key = (str(cache_root.resolve()), task_id, fingerprint)
    with _PUBLICATION_LOCKS_GUARD:
        lock = _PUBLICATION_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _PUBLICATION_LOCKS[key] = lock
        return lock


_MODEL_CALL_FIELDS = (
    "provider",
    "model",
    "model_id",
    "revision",
    "device",
    "seed",
    "parameters",
    "width",
    "height",
    "fps",
    "duration_sec",
    "latency_ms",
    "cost_basis",
    "cost_usd",
)


def _cost_from_basis(cost_basis: object) -> float | None:
    """Best-effort USD figure from an adapter's cost_basis; local providers report 0."""
    if isinstance(cost_basis, dict):
        for key in ("cost_usd", "estimated_cost_usd", "usd"):
            value = cost_basis.get(key)
            if isinstance(value, int | float):
                return float(value)
        return None
    if isinstance(cost_basis, str) and cost_basis.lower().startswith(("local", "not-applicable")):
        return 0.0
    if cost_basis is None:
        return 0.0  # deterministic in-process step (validation, subtitles, FFmpeg assembly)
    return None  # hosted/estimated basis: see COSTS.md for the list-price equivalent


@dataclass(frozen=True)
class _PreparedTask:
    fp_result: WorkflowFingerprintResult
    upstream_hashes: dict[str, str]
    upstream_artifacts: dict[str, tuple[Path, ...]]
    handler: WorkflowTaskHandler
    reason: str | None


class WorkflowExecutor(WorkflowEnginePort):
    """Executes DAG workflow plans with bounded concurrency, persistence, resume, and targeting."""

    def __init__(
        self,
        dag_builder: WorkflowDagBuilder,
        artifacts_root: Path | None = None,
        staging_root: Path | None = None,
        default_max_concurrency: int = 2,
        retry_policy: RetryPolicy | None = None,
        state_store: WorkflowStateStorePort | None = None,
        event_sink: WorkflowEventSinkPort | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        random_fn: Callable[[], float] = random.random,
    ) -> None:
        if default_max_concurrency < 1:
            raise ValueError("default_max_concurrency must be >= 1")
        self.dag_builder = dag_builder
        cache_parent = dag_builder.cache_store.cache_root.parent
        self.artifacts_root = (artifacts_root or (cache_parent / "artifacts")).resolve()
        self.staging_root = (staging_root or (cache_parent / "staging")).resolve()
        self.default_max_concurrency = default_max_concurrency
        self.retry_policy = retry_policy or RetryPolicy()
        self.state_store = state_store
        self.event_sink = event_sink
        self.sleep_fn = sleep_fn
        self.random_fn = random_fn

    def build_plan(self, storyboard: Storyboard) -> WorkflowDagPlan:
        return self.dag_builder.build_plan(storyboard)

    def build_dry_run(
        self,
        storyboard: Storyboard,
        request: WorkflowDryRunRequest | None = None,
    ) -> WorkflowDryRunPlan:
        return self.dag_builder.build_dry_run(
            storyboard,
            request=request,
            state_store=self.state_store,
        )

    def invalidate(self, request: WorkflowInvalidationRequest) -> WorkflowInvalidationResult:
        """Globally invalidate shared cache entries and managed artifacts for selected tasks."""
        cache_store = self.dag_builder.cache_store
        if request.task_ids is not None:
            if len(request.task_ids) == 0:
                raise ValueError("task_ids must not be empty when provided for invalidation.")
            seed_ids = set(request.task_ids)
            dag: WorkflowDagPlan | None = (
                self.dag_builder.build_plan(request.storyboard)
                if request.storyboard is not None
                else None
            )
            if dag is not None:
                unknown = seed_ids - {task.task_id for task in dag.tasks}
                if unknown:
                    raise ValueError(
                        f"Unknown task_id(s) for invalidation: {', '.join(sorted(unknown))}"
                    )
        else:
            if request.storyboard is None:
                raise ValueError(
                    "storyboard is required when invalidating by target_stages or target_shots."
                )
            dag = self.dag_builder.build_plan(request.storyboard)
            selection = self.dag_builder.resolve_target_selection(
                request.storyboard,
                dag,
                target_stages=request.target_stages,
                target_shots=request.target_shots,
            )
            seed_ids = set(selection.target_task_ids)

        if request.cascade_downstream and dag is not None:
            target_ids = self.dag_builder.downstream_dependents(dag, seed_ids)
        else:
            target_ids = seed_ids

        ordered_ids = (
            tuple(task.task_id for task in dag.tasks if task.task_id in target_ids)
            if dag is not None
            else tuple(sorted(target_ids))
        )

        removed_entries = 0
        removed_paths: list[Path] = []
        with cache_store.acquire_exclusive_lock():
            for task_id in ordered_ids:
                if request.fingerprint is not None:
                    lock = _get_publication_lock(
                        cache_store.cache_root,
                        task_id,
                        request.fingerprint,
                    )
                    with lock:
                        count, paths = cache_store.invalidate_task(
                            task_id,
                            self.artifacts_root,
                            fingerprint=request.fingerprint,
                        )
                else:
                    task_dir = cache_store.task_cache_dir(task_id)
                    fingerprints = (
                        [p.name for p in task_dir.iterdir() if p.is_dir()]
                        if task_dir.exists()
                        else []
                    )
                    for fp in fingerprints:
                        with _get_publication_lock(cache_store.cache_root, task_id, fp):
                            pass
                    count, paths = cache_store.invalidate_task(
                        task_id,
                        self.artifacts_root,
                    )
                removed_entries += count
                removed_paths.extend(paths)

        warnings: list[str] = []
        self._emit_event(
            callback=None,
            event_lock=threading.Lock(),
            warnings=warnings,
            event=WorkflowRunEvent(
                run_id="global_cache",
                event="cache_invalidated",
                status="completed",
                details={
                    "invalidated_task_ids": list(ordered_ids),
                    "removed_cache_entries": removed_entries,
                    "cascade_downstream": request.cascade_downstream,
                },
            ),
        )
        return WorkflowInvalidationResult(
            invalidated_task_ids=ordered_ids,
            removed_cache_entries=removed_entries,
            removed_artifact_paths=tuple(removed_paths),
        )

    def execute(self, request: WorkflowExecutionRequest) -> WorkflowExecutionResult:
        max_concurrency = (
            self.default_max_concurrency
            if request.max_concurrency is None
            else request.max_concurrency
        )
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be >= 1")

        policy = self._effective_retry_policy(request.max_attempts)
        dag = self.dag_builder.build_plan(request.storyboard)
        resumed = request.resume_run_id is not None

        if resumed:
            if self.state_store is None:
                raise MissingWorkflowStateError(
                    "Cannot resume workflow without a configured WorkflowStateStorePort."
                )
            if request.run_id is not None and request.run_id != request.resume_run_id:
                raise ValueError(
                    f"Conflicting run_id ({request.run_id!r}) and "
                    f"resume_run_id ({request.resume_run_id!r})."
                )
            assert request.resume_run_id is not None
            run_id = request.resume_run_id
        else:
            self.dag_builder.resolve_target_selection(
                request.storyboard,
                dag,
                target_stages=request.target_stages,
                target_shots=request.target_shots,
                full_run=request.full_run,
                force=request.force,
                force_stages=request.force_stages,
                force_shots=request.force_shots,
                force_task_ids=request.force_task_ids,
            )
            run_id = request.run_id or f"run_{uuid4().hex}"

        run_lock_cm = (
            self.state_store.acquire_run_lock(run_id)
            if self.state_store is not None
            else nullcontext()
        )

        with run_lock_cm:
            persisted_state: WorkflowRunState | None = None
            if resumed:
                assert self.state_store is not None
                persisted_state = self.state_store.load_run_state(run_id)
                if persisted_state is None:
                    raise MissingWorkflowStateError(
                        f"No persisted workflow state found for run '{run_id}'."
                    )
                selection = self.dag_builder.resolve_resume_selection(
                    request.storyboard,
                    dag,
                    persisted_state,
                    target_stages=request.target_stages,
                    target_shots=request.target_shots,
                    full_run=request.full_run,
                    force=request.force,
                    force_stages=request.force_stages,
                    force_shots=request.force_shots,
                    force_task_ids=request.force_task_ids,
                )
            else:
                if self.state_store is not None and request.run_id is not None:
                    existing_run = self.state_store.load_run_state(run_id)
                    if existing_run is not None:
                        raise ValueError(
                            f"Workflow run '{run_id}' already exists; pass resume_run_id to resume."
                        )
                selection = self.dag_builder.resolve_target_selection(
                    request.storyboard,
                    dag,
                    target_stages=request.target_stages,
                    target_shots=request.target_shots,
                    full_run=request.full_run,
                    force=request.force,
                    force_stages=request.force_stages,
                    force_shots=request.force_shots,
                    force_task_ids=request.force_task_ids,
                )

            with self.dag_builder.cache_store.acquire_shared_lock():
                return self._execute_locked(
                    request=request,
                    dag=dag,
                    selection=selection,
                    run_id=run_id,
                    max_concurrency=max_concurrency,
                    policy=policy,
                    persisted_state=persisted_state,
                    resumed=resumed,
                )

    def _execute_locked(
        self,
        *,
        request: WorkflowExecutionRequest,
        dag: WorkflowDagPlan,
        selection: TargetSelection,
        run_id: str,
        max_concurrency: int,
        policy: RetryPolicy,
        persisted_state: WorkflowRunState | None,
        resumed: bool,
    ) -> WorkflowExecutionResult:
        tasks_by_id = {task.task_id: task for task in dag.tasks}
        event_lock = threading.Lock()
        state_lock = threading.Lock()
        warnings: list[str] = []

        now = self._now_iso()
        storyboard_sha256 = self._storyboard_sha256(request.storyboard)
        run_state = self._init_run_state(
            run_id=run_id,
            storyboard_sha256=storyboard_sha256,
            dag=dag,
            selection=selection,
            persisted_state=persisted_state,
            now=now,
        )
        self._persist_state(run_state, state_lock)

        self._emit_event(
            callback=None,
            event_lock=event_lock,
            warnings=warnings,
            event=WorkflowRunEvent(
                run_id=run_id,
                event="run_resumed" if resumed else "run_started",
                status="running",
                resumed=resumed,
                resume_count=run_state.resume_count,
                target_stages=selection.target_stages,
                target_shots=selection.target_shots,
            ),
        )

        for task in dag.tasks:
            initial_status: WorkflowTaskStatus = (
                "excluded" if task.task_id in selection.excluded_task_ids else "pending"
            )
            self._emit_event(
                callback=request.on_task_state_change,
                event_lock=event_lock,
                warnings=warnings,
                event=WorkflowTaskStateEvent(
                    run_id=run_id,
                    task_id=task.task_id,
                    stage=task.stage,
                    shot_id=task.shot_id,
                    status=initial_status,
                    attempt=0,
                    reason=(
                        "excluded_outside_target_scope"
                        if initial_status == "excluded"
                        else None
                    ),
                ),
            )

        dependency_map = {task.task_id: set(task.dependencies) for task in dag.tasks}
        sorter = TopologicalSorter(dependency_map)
        sorter.prepare()

        records: dict[str, WorkflowTaskExecutionRecord] = {}
        pending_ready: deque[str] = deque()
        prepared_misses: dict[str, _PreparedTask] = {}
        in_flight: dict[Future[WorkflowTaskExecutionRecord], str] = {}

        with ThreadPoolExecutor(max_workers=max_concurrency) as pool:
            while sorter.is_active() or pending_ready or in_flight:
                for task_id in sorter.get_ready():
                    pending_ready.append(task_id)

                progressed_non_blocking = False
                remaining_ready: deque[str] = deque()

                while pending_ready:
                    task_id = pending_ready.popleft()
                    task = tasks_by_id[task_id]

                    if task_id in selection.excluded_task_ids:
                        records[task_id] = WorkflowTaskExecutionRecord(
                            task_id=task.task_id,
                            stage=task.stage,
                            shot_id=task.shot_id,
                            status="excluded",
                            fingerprint=None,
                            output_bundle_hash=None,
                            output_paths=(),
                            attempts=0,
                            cache_hit=False,
                            reason="excluded_outside_target_scope",
                        )
                        sorter.done(task_id)
                        progressed_non_blocking = True
                        continue

                    failed_deps = [
                        dep
                        for dep in task.dependencies
                        if records[dep].status in ("failed", "skipped")
                    ]
                    if failed_deps:
                        rec = self._skipped_record(task, failed_deps)
                        records[task_id] = rec
                        run_state = self._update_task_state(
                            run_state=run_state,
                            record=rec,
                            started_at=None,
                            state_lock=state_lock,
                        )
                        self._emit_event(
                            callback=request.on_task_state_change,
                            event_lock=event_lock,
                            warnings=warnings,
                            event=WorkflowTaskStateEvent(
                                run_id=run_id,
                                task_id=task.task_id,
                                stage=task.stage,
                                shot_id=task.shot_id,
                                status="skipped",
                                attempt=0,
                                reason="upstream_dependency_failed",
                                error=rec.error,
                            ),
                        )
                        sorter.done(task_id)
                        progressed_non_blocking = True
                        continue

                    if task_id in prepared_misses:
                        remaining_ready.append(task_id)
                        continue

                    upstream_hashes = {
                        dep: records[dep].output_bundle_hash or "MISSING"
                        for dep in task.dependencies
                    }
                    upstream_artifacts = {
                        dep: records[dep].output_paths for dep in task.dependencies
                    }
                    fp_result = self.dag_builder.fingerprint_builder.build(
                        storyboard=request.storyboard,
                        task=task,
                        upstream_artifact_hashes=upstream_hashes,
                    )

                    is_forced = task_id in selection.forced_task_ids
                    prior_task_state = (
                        persisted_state.tasks.get(task_id)
                        if persisted_state is not None
                        else None
                    )
                    reusable_manifest, miss_reason = self._evaluate_reusability(
                        task_id=task_id,
                        fingerprint=fp_result.fingerprint,
                        is_forced=is_forced,
                        prior_task_state=prior_task_state,
                    )

                    if reusable_manifest is not None:
                        rec = self._cached_record(
                            task,
                            fp_result.fingerprint,
                            reusable_manifest,
                            reason=miss_reason,
                        )
                        records[task_id] = rec
                        run_state = self._update_task_state(
                            run_state=run_state,
                            record=rec,
                            started_at=None,
                            state_lock=state_lock,
                        )
                        self._emit_event(
                            callback=request.on_task_state_change,
                            event_lock=event_lock,
                            warnings=warnings,
                            event=WorkflowTaskStateEvent(
                                run_id=run_id,
                                task_id=task.task_id,
                                stage=task.stage,
                                shot_id=task.shot_id,
                                status="cached",
                                attempt=0,
                                fingerprint=fp_result.fingerprint,
                                cache_hit=True,
                                reason=miss_reason,
                            ),
                        )
                        sorter.done(task_id)
                        progressed_non_blocking = True
                        continue

                    handler = self._resolve_handler(request, task)
                    if handler is None:
                        rec = self._failed_record(
                            task=task,
                            fingerprint=fp_result.fingerprint,
                            attempts=0,
                            error=f"No task handler registered for stage '{task.stage}'",
                            error_category="permanent",
                            reason="missing_handler",
                        )
                        records[task_id] = rec
                        run_state = self._update_task_state(
                            run_state=run_state,
                            record=rec,
                            started_at=None,
                            state_lock=state_lock,
                        )
                        self._emit_event(
                            callback=request.on_task_state_change,
                            event_lock=event_lock,
                            warnings=warnings,
                            event=WorkflowTaskStateEvent(
                                run_id=run_id,
                                task_id=task.task_id,
                                stage=task.stage,
                                shot_id=task.shot_id,
                                status="failed",
                                attempt=0,
                                fingerprint=fp_result.fingerprint,
                                reason="missing_handler",
                                error=rec.error,
                                error_category="permanent",
                            ),
                        )
                        sorter.done(task_id)
                        progressed_non_blocking = True
                        continue

                    prepared_misses[task_id] = _PreparedTask(
                        fp_result=fp_result,
                        upstream_hashes=upstream_hashes,
                        upstream_artifacts=upstream_artifacts,
                        handler=handler,
                        reason=miss_reason,
                    )
                    remaining_ready.append(task_id)

                pending_ready = remaining_ready
                if progressed_non_blocking:
                    continue

                while pending_ready and len(in_flight) < max_concurrency:
                    task_id = pending_ready.popleft()
                    task = tasks_by_id[task_id]
                    prepared = prepared_misses.pop(task_id)
                    started_at = self._now_iso()
                    run_state = self._mark_task_running(
                        run_state=run_state,
                        task=task,
                        fingerprint=prepared.fp_result.fingerprint,
                        started_at=started_at,
                        state_lock=state_lock,
                    )
                    future = pool.submit(
                        self._execute_task,
                        run_id=run_id,
                        storyboard=request.storyboard,
                        task=task,
                        fp_result=prepared.fp_result,
                        upstream_artifacts=prepared.upstream_artifacts,
                        upstream_hashes=prepared.upstream_hashes,
                        handler=prepared.handler,
                        policy=policy,
                        is_forced=task_id in selection.forced_task_ids,
                        miss_reason=prepared.reason,
                        on_task_state_change=request.on_task_state_change,
                        event_lock=event_lock,
                        warnings=warnings,
                    )
                    in_flight[future] = task_id

                if in_flight:
                    done_futures, _ = wait(in_flight.keys(), return_when=FIRST_COMPLETED)
                    for future in done_futures:
                        task_id = in_flight.pop(future)
                        task = tasks_by_id[task_id]
                        record = future.result()
                        records[task_id] = record
                        run_state = self._update_task_state(
                            run_state=run_state,
                            record=record,
                            started_at=None,
                            state_lock=state_lock,
                        )
                        self._emit_event(
                            callback=request.on_task_state_change,
                            event_lock=event_lock,
                            warnings=warnings,
                            event=WorkflowTaskStateEvent(
                                run_id=run_id,
                                task_id=task.task_id,
                                stage=task.stage,
                                shot_id=task.shot_id,
                                status=record.status,
                                attempt=record.attempts,
                                fingerprint=record.fingerprint,
                                cache_hit=record.cache_hit,
                                reason=record.reason,
                                error=record.error,
                                error_category=record.error_category,
                            ),
                        )
                        sorter.done(task_id)

        ordered_records = tuple(records[task.task_id] for task in dag.tasks)
        overall_status: Literal["succeeded", "failed"] = (
            "failed"
            if any(record.status == "failed" for record in ordered_records)
            else "succeeded"
        )
        final_run_status: Literal["completed", "failed"] = (
            "completed" if overall_status == "succeeded" else "failed"
        )
        run_state = WorkflowRunState(
            schema_version=run_state.schema_version,
            run_id=run_state.run_id,
            storyboard_sha256=run_state.storyboard_sha256,
            status=final_run_status,
            pid=run_state.pid,
            resume_count=run_state.resume_count,
            full_run=run_state.full_run,
            target_stages=run_state.target_stages,
            target_shots=run_state.target_shots,
            forced_task_ids=run_state.forced_task_ids,
            created_at=run_state.created_at,
            last_resumed_at=run_state.last_resumed_at,
            updated_at=self._now_iso(),
            tasks=run_state.tasks,
        )
        self._persist_state(run_state, state_lock)
        self._emit_event(
            callback=None,
            event_lock=event_lock,
            warnings=warnings,
            event=WorkflowRunEvent(
                run_id=run_id,
                event="run_completed" if overall_status == "succeeded" else "run_failed",
                status=final_run_status,
                resumed=resumed,
                resume_count=run_state.resume_count,
                target_stages=selection.target_stages,
                target_shots=selection.target_shots,
            ),
        )
        return WorkflowExecutionResult(
            run_id=run_id,
            status=overall_status,
            task_results=ordered_records,
            resumed=resumed,
            warnings=tuple(warnings),
        )

    def _evaluate_reusability(
        self,
        *,
        task_id: str,
        fingerprint: str,
        is_forced: bool,
        prior_task_state: WorkflowTaskStateRecord | None,
    ) -> tuple[WorkflowCacheManifest | None, str]:
        if is_forced:
            return None, "forced_by_request"

        cache_decision = self.dag_builder.cache_store.evaluate_fingerprint(
            task_id=task_id,
            fingerprint=fingerprint,
        )

        if prior_task_state is not None:
            if prior_task_state.status == "running":
                return None, "resume_interrupted_task"
            if prior_task_state.status in ("failed", "skipped"):
                return None, "resume_failed_or_skipped"
            if (
                prior_task_state.status in ("succeeded", "cached")
                and prior_task_state.fingerprint != fingerprint
            ):
                return None, "resume_stale_fingerprint"

        if cache_decision.cache_status == "hit" and cache_decision.manifest is not None:
            if prior_task_state is not None and prior_task_state.output_paths:
                manifest_paths = {
                    Path(item.path).resolve()
                    for item in cache_decision.manifest.output_artifacts
                }
                persisted_paths = {
                    (self.artifacts_root / rel).resolve()
                    for rel in prior_task_state.output_paths
                }
                if not persisted_paths.issubset(manifest_paths):
                    return None, "resume_output_reference_mismatch"
            reason = (
                "resumed_valid_cache"
                if prior_task_state is not None
                and prior_task_state.status in ("succeeded", "cached")
                else cache_decision.reason
            )
            return cache_decision.manifest, reason

        return None, cache_decision.reason

    def _init_run_state(
        self,
        *,
        run_id: str,
        storyboard_sha256: str,
        dag: WorkflowDagPlan,
        selection: TargetSelection,
        persisted_state: WorkflowRunState | None,
        now: str,
    ) -> WorkflowRunState:
        tasks: dict[str, WorkflowTaskStateRecord] = {}
        for task in dag.tasks:
            prior = persisted_state.tasks.get(task.task_id) if persisted_state is not None else None
            initial_status: WorkflowTaskStatus = (
                "excluded" if task.task_id in selection.excluded_task_ids else "pending"
            )
            if prior is not None:
                tasks[task.task_id] = WorkflowTaskStateRecord(
                    task_id=task.task_id,
                    stage=task.stage,
                    shot_id=task.shot_id,
                    status=initial_status,
                    fingerprint=prior.fingerprint,
                    output_bundle_hash=prior.output_bundle_hash,
                    output_paths=prior.output_paths,
                    attempts=0,
                    total_attempts=prior.total_attempts,
                    cache_hit=prior.cache_hit,
                    prior_status=prior.status,
                    started_at=prior.started_at,
                    updated_at=now,
                    error=None,
                    error_category=None,
                )
            else:
                tasks[task.task_id] = WorkflowTaskStateRecord(
                    task_id=task.task_id,
                    stage=task.stage,
                    shot_id=task.shot_id,
                    status=initial_status,
                    fingerprint=None,
                    output_bundle_hash=None,
                    output_paths=(),
                    attempts=0,
                    total_attempts=0,
                    cache_hit=False,
                    prior_status=None,
                    started_at=None,
                    updated_at=now,
                )

        return WorkflowRunState(
            schema_version="1.0.0",
            run_id=run_id,
            storyboard_sha256=storyboard_sha256,
            status="running",
            pid=os.getpid(),
            resume_count=(persisted_state.resume_count + 1) if persisted_state is not None else 0,
            full_run=selection.full_run,
            target_stages=selection.target_stages,
            target_shots=selection.target_shots,
            forced_task_ids=tuple(sorted(selection.forced_task_ids)),
            created_at=persisted_state.created_at if persisted_state is not None else now,
            last_resumed_at=now if persisted_state is not None else None,
            updated_at=now,
            tasks=tasks,
        )

    def _mark_task_running(
        self,
        *,
        run_state: WorkflowRunState,
        task: WorkflowTask,
        fingerprint: str,
        started_at: str,
        state_lock: threading.Lock,
    ) -> WorkflowRunState:
        with state_lock:
            existing = run_state.tasks[task.task_id]
            updated_tasks = dict(run_state.tasks)
            updated_tasks[task.task_id] = WorkflowTaskStateRecord(
                task_id=task.task_id,
                stage=task.stage,
                shot_id=task.shot_id,
                status="running",
                fingerprint=fingerprint,
                output_bundle_hash=existing.output_bundle_hash,
                output_paths=existing.output_paths,
                attempts=1,
                total_attempts=existing.total_attempts,
                cache_hit=False,
                prior_status=existing.prior_status,
                started_at=started_at,
                updated_at=started_at,
            )
            next_state = WorkflowRunState(
                schema_version=run_state.schema_version,
                run_id=run_state.run_id,
                storyboard_sha256=run_state.storyboard_sha256,
                status=run_state.status,
                pid=run_state.pid,
                resume_count=run_state.resume_count,
                full_run=run_state.full_run,
                target_stages=run_state.target_stages,
                target_shots=run_state.target_shots,
                forced_task_ids=run_state.forced_task_ids,
                created_at=run_state.created_at,
                last_resumed_at=run_state.last_resumed_at,
                updated_at=started_at,
                tasks=updated_tasks,
            )
            if self.state_store is not None:
                self.state_store.save_run_state(next_state)
            return next_state

    def _update_task_state(
        self,
        *,
        run_state: WorkflowRunState,
        record: WorkflowTaskExecutionRecord,
        started_at: str | None,
        state_lock: threading.Lock,
    ) -> WorkflowRunState:
        now = self._now_iso()
        with state_lock:
            existing = run_state.tasks[record.task_id]
            rel_paths = tuple(self._to_relative_artifact_path(p) for p in record.output_paths)
            updated_tasks = dict(run_state.tasks)
            updated_tasks[record.task_id] = WorkflowTaskStateRecord(
                task_id=record.task_id,
                stage=record.stage,
                shot_id=record.shot_id,
                status=record.status,
                fingerprint=record.fingerprint,
                output_bundle_hash=record.output_bundle_hash,
                output_paths=rel_paths,
                attempts=record.attempts,
                total_attempts=existing.total_attempts + record.attempts,
                cache_hit=record.cache_hit,
                prior_status=existing.prior_status,
                started_at=started_at or existing.started_at,
                updated_at=now,
                error=record.error,
                error_category=record.error_category,
            )
            next_state = WorkflowRunState(
                schema_version=run_state.schema_version,
                run_id=run_state.run_id,
                storyboard_sha256=run_state.storyboard_sha256,
                status=run_state.status,
                pid=run_state.pid,
                resume_count=run_state.resume_count,
                full_run=run_state.full_run,
                target_stages=run_state.target_stages,
                target_shots=run_state.target_shots,
                forced_task_ids=run_state.forced_task_ids,
                created_at=run_state.created_at,
                last_resumed_at=run_state.last_resumed_at,
                updated_at=now,
                tasks=updated_tasks,
            )
            if self.state_store is not None:
                self.state_store.save_run_state(next_state)
            return next_state

    def _persist_state(self, state: WorkflowRunState, state_lock: threading.Lock) -> None:
        if self.state_store is None:
            return
        with state_lock:
            self.state_store.save_run_state(state)

    def _to_relative_artifact_path(self, path: Path) -> str:
        resolved = path.resolve()
        if not resolved.is_relative_to(self.artifacts_root):
            raise ValueError(f"Output path escapes managed artifacts_root: {path}")
        return resolved.relative_to(self.artifacts_root).as_posix()

    def _effective_retry_policy(self, max_attempts: int | None) -> RetryPolicy:
        if max_attempts is None:
            return self.retry_policy
        return RetryPolicy(
            max_attempts=max_attempts,
            base_delay_sec=self.retry_policy.base_delay_sec,
            max_delay_sec=self.retry_policy.max_delay_sec,
            backoff_factor=self.retry_policy.backoff_factor,
            jitter_ratio=self.retry_policy.jitter_ratio,
        )

    @staticmethod
    def _resolve_handler(
        request: WorkflowExecutionRequest,
        task: WorkflowTask,
    ) -> WorkflowTaskHandler | None:
        return request.task_handlers.get(task.task_id) or request.task_handlers.get(task.stage)

    def _execute_task(
        self,
        *,
        run_id: str,
        storyboard: Storyboard,
        task: WorkflowTask,
        fp_result: WorkflowFingerprintResult,
        upstream_artifacts: dict[str, tuple[Path, ...]],
        upstream_hashes: dict[str, str],
        handler: WorkflowTaskHandler,
        policy: RetryPolicy,
        is_forced: bool,
        miss_reason: str | None,
        on_task_state_change: Callable[[WorkflowTaskStateEvent], None] | None,
        event_lock: threading.Lock,
        warnings: list[str],
    ) -> WorkflowTaskExecutionRecord:
        def _run_attempt(attempt: int) -> tuple[tuple[Path, ...], str]:
            self._emit_event(
                callback=on_task_state_change,
                event_lock=event_lock,
                warnings=warnings,
                event=WorkflowTaskStateEvent(
                    run_id=run_id,
                    task_id=task.task_id,
                    stage=task.stage,
                    shot_id=task.shot_id,
                    status="running",
                    attempt=attempt,
                    fingerprint=fp_result.fingerprint,
                    reason=miss_reason,
                ),
            )
            safe_task_dir = quote(task.task_id, safe="._-")
            attempt_staging = (
                self.staging_root / run_id / safe_task_dir / f"attempt_{attempt}_{uuid4().hex}"
            )
            attempt_staging.mkdir(parents=True, exist_ok=True)
            context = WorkflowTaskContext(
                run_id=run_id,
                storyboard=storyboard,
                task=task,
                fingerprint=fp_result.fingerprint,
                attempt=attempt,
                staging_dir=attempt_staging,
                upstream_artifacts=upstream_artifacts,
                upstream_hashes=upstream_hashes,
            )
            try:
                call_started = time.perf_counter()
                try:
                    task_output = handler(context)
                except Exception as exc:
                    self._emit_model_call(
                        run_id=run_id,
                        task=task,
                        attempt=attempt,
                        fingerprint=fp_result.fingerprint,
                        wall_ms=(time.perf_counter() - call_started) * 1000,
                        metadata={},
                        status="failed",
                        error=str(exc),
                        event_lock=event_lock,
                        warnings=warnings,
                    )
                    raise
                self._emit_model_call(
                    run_id=run_id,
                    task=task,
                    attempt=attempt,
                    fingerprint=fp_result.fingerprint,
                    wall_ms=(time.perf_counter() - call_started) * 1000,
                    metadata=task_output.metadata,
                    status="succeeded",
                    error=None,
                    event_lock=event_lock,
                    warnings=warnings,
                )
                validated_paths = self._validate_task_outputs(task_output, attempt_staging)
                return self._publish_and_cache(
                    task=task,
                    fp_result=fp_result,
                    staging_dir=attempt_staging,
                    staged_outputs=validated_paths,
                    input_summary=task_output.input_summary,
                    overwrite_existing=is_forced,
                )
            finally:
                shutil.rmtree(attempt_staging, ignore_errors=True)
                try:
                    task_staging_dir = attempt_staging.parent
                    if task_staging_dir.exists() and not any(task_staging_dir.iterdir()):
                        task_staging_dir.rmdir()
                except OSError:
                    pass

        outcome = execute_with_retry(
            _run_attempt,
            policy,
            sleep_fn=self.sleep_fn,
            random_fn=self.random_fn,
        )
        if outcome.succeeded and outcome.value is not None:
            published_paths, bundle_hash = outcome.value
            return WorkflowTaskExecutionRecord(
                task_id=task.task_id,
                stage=task.stage,
                shot_id=task.shot_id,
                status="succeeded",
                fingerprint=fp_result.fingerprint,
                output_bundle_hash=bundle_hash,
                output_paths=published_paths,
                attempts=outcome.attempts,
                cache_hit=False,
                reason=miss_reason,
            )

        assert outcome.error is not None
        return self._failed_record(
            task=task,
            fingerprint=fp_result.fingerprint,
            attempts=outcome.attempts,
            error=str(outcome.error),
            error_category=outcome.error_category,
            reason=miss_reason,
        )

    @staticmethod
    def _validate_task_outputs(
        task_output: WorkflowTaskOutput,
        staging_dir: Path,
    ) -> tuple[Path, ...]:
        if not isinstance(task_output, WorkflowTaskOutput):
            raise PermanentTaskError("Task handler must return WorkflowTaskOutput")
        if not task_output.output_paths:
            raise PermanentTaskError("Task handler returned no output_paths")

        staging_root = staging_dir.resolve()
        validated: list[Path] = []
        seen_rel_paths: set[Path] = set()
        for raw_path in task_output.output_paths:
            if not raw_path.exists() or not raw_path.is_file():
                raise PermanentTaskError(f"Task output file does not exist: {raw_path}")
            resolved = raw_path.resolve()
            if not resolved.is_relative_to(staging_root):
                raise PermanentTaskError(
                    f"Task output must reside inside isolated staging_dir: {raw_path}"
                )
            rel_path = resolved.relative_to(staging_root)
            if rel_path in seen_rel_paths:
                raise PermanentTaskError(f"Duplicate task output relative path: {rel_path}")
            seen_rel_paths.add(rel_path)
            validated.append(resolved)

        return tuple(validated)

    def _publish_and_cache(
        self,
        *,
        task: WorkflowTask,
        fp_result: WorkflowFingerprintResult,
        staging_dir: Path,
        staged_outputs: tuple[Path, ...],
        input_summary: dict[str, object],
        overwrite_existing: bool = False,
    ) -> tuple[tuple[Path, ...], str]:
        """Coordinate safe output publication and manifest creation across in-process threads."""
        cache_store: WorkflowCacheStore = self.dag_builder.cache_store
        pub_lock = _get_publication_lock(
            cache_store.cache_root,
            task.task_id,
            fp_result.fingerprint,
        )
        with pub_lock:
            if overwrite_existing:
                cache_store.invalidate_task(
                    task.task_id,
                    self.artifacts_root,
                    fingerprint=fp_result.fingerprint,
                )
            else:
                existing = cache_store.evaluate_fingerprint(task.task_id, fp_result.fingerprint)
                if existing.cache_status == "hit" and existing.manifest is not None:
                    existing_paths = tuple(
                        Path(item.path) for item in existing.manifest.output_artifacts
                    )
                    return existing_paths, existing.manifest.output_bundle_hash

            safe_task_dir = quote(task.task_id, safe="._-")
            publish_dir = self.artifacts_root / safe_task_dir / fp_result.fingerprint
            publish_dir.mkdir(parents=True, exist_ok=True)
            staging_root = staging_dir.resolve()

            staged_pairs: list[tuple[Path, Path, Path]] = []
            published_paths: list[Path] = []
            try:
                for staged_file in staged_outputs:
                    rel_path = staged_file.relative_to(staging_root)
                    dest_path = publish_dir / rel_path
                    dest_path.parent.mkdir(parents=True, exist_ok=True)
                    temp_dest = dest_path.with_name(f".{dest_path.name}.{uuid4().hex}.tmp")
                    staged_pairs.append((staged_file, temp_dest, dest_path))
                    shutil.copyfile(staged_file, temp_dest)

                for _staged_file, temp_dest, dest_path in staged_pairs:
                    temp_dest.replace(dest_path)
                    published_paths.append(dest_path)

                summary_payload = dict(input_summary)
                summary_payload.setdefault("task_id", task.task_id)
                summary_payload.setdefault("stage", task.stage)
                manifest_path = cache_store.write_manifest(
                    task=task,
                    fingerprint=fp_result.fingerprint,
                    fingerprint_input=fp_result.fingerprint_input,
                    input_summary=summary_payload,
                    output_paths=published_paths,
                )
                decision = cache_store.evaluate_fingerprint(task.task_id, fp_result.fingerprint)
                if decision.cache_status != "hit" or decision.manifest is None:
                    raise PermanentTaskError(
                        f"Published cache manifest failed integrity verification: {manifest_path}"
                    )
                return tuple(published_paths), decision.manifest.output_bundle_hash
            except Exception:
                for promoted_path in published_paths:
                    try:
                        if promoted_path.exists():
                            promoted_path.unlink()
                    except OSError:
                        pass
                raise
            finally:
                for _staged_file, temp_dest, _dest_path in staged_pairs:
                    try:
                        if temp_dest.exists():
                            temp_dest.unlink()
                    except OSError:
                        pass

    @staticmethod
    def _cached_record(
        task: WorkflowTask,
        fingerprint: str,
        manifest: WorkflowCacheManifest,
        *,
        reason: str | None = None,
    ) -> WorkflowTaskExecutionRecord:
        return WorkflowTaskExecutionRecord(
            task_id=task.task_id,
            stage=task.stage,
            shot_id=task.shot_id,
            status="cached",
            fingerprint=fingerprint,
            output_bundle_hash=manifest.output_bundle_hash,
            output_paths=tuple(Path(item.path) for item in manifest.output_artifacts),
            attempts=0,
            cache_hit=True,
            reason=reason,
        )

    @staticmethod
    def _skipped_record(
        task: WorkflowTask,
        failed_deps: list[str],
    ) -> WorkflowTaskExecutionRecord:
        joined = ", ".join(failed_deps)
        return WorkflowTaskExecutionRecord(
            task_id=task.task_id,
            stage=task.stage,
            shot_id=task.shot_id,
            status="skipped",
            fingerprint=None,
            output_bundle_hash=None,
            output_paths=(),
            attempts=0,
            cache_hit=False,
            error=f"Skipped because upstream dependency did not succeed: {joined}",
            reason="upstream_dependency_failed",
        )

    @staticmethod
    def _failed_record(
        *,
        task: WorkflowTask,
        fingerprint: str | None,
        attempts: int,
        error: str,
        error_category: WorkflowErrorCategory | None,
        reason: str | None = None,
    ) -> WorkflowTaskExecutionRecord:
        return WorkflowTaskExecutionRecord(
            task_id=task.task_id,
            stage=task.stage,
            shot_id=task.shot_id,
            status="failed",
            fingerprint=fingerprint,
            output_bundle_hash=None,
            output_paths=(),
            attempts=attempts,
            cache_hit=False,
            error=error,
            error_category=error_category,
            reason=reason,
        )

    def _emit_model_call(
        self,
        *,
        run_id: str,
        task: WorkflowTask,
        attempt: int,
        fingerprint: str,
        wall_ms: float,
        metadata: dict[str, object],
        status: str,
        error: str | None,
        event_lock: threading.Lock,
        warnings: list[str],
    ) -> None:
        """Write one `model_call` line per handler invocation (model, params, seed, latency, cost).

        Cache hits never reach this method, so every `model_call` line is real work.
        """
        sink = self.event_sink
        emit_record = getattr(sink, "emit_record", None)
        if not callable(emit_record):
            return
        record: dict[str, object] = {
            "event": "model_call",
            "run_id": run_id,
            "task_id": task.task_id,
            "stage": task.stage,
            "shot_id": task.shot_id,
            "attempt": attempt,
            "fingerprint": fingerprint,
            "status": status,
            "error": error,
            "wall_ms": round(wall_ms, 1),
        }
        for key in _MODEL_CALL_FIELDS:
            if key in metadata:
                record[key] = metadata[key]
        record.setdefault("latency_ms", record["wall_ms"])
        if "model" not in record and "model_id" in record:
            record["model"] = record["model_id"]
        if "cost_usd" not in record:
            record["cost_usd"] = _cost_from_basis(metadata.get("cost_basis"))
        with event_lock:
            try:
                emit_record(record)
            except Exception as exc:
                warnings.append(f"event_sink_error:{exc}")

    def _emit_event(
        self,
        *,
        callback: Callable[[WorkflowTaskStateEvent], None] | None,
        event_lock: threading.Lock,
        warnings: list[str],
        event: WorkflowRunEvent | WorkflowTaskStateEvent,
    ) -> None:
        with event_lock:
            if isinstance(event, WorkflowTaskStateEvent) and callback is not None:
                try:
                    callback(event)
                except Exception as exc:
                    warnings.append(f"task_state_callback_error:{event.task_id}:{exc}")
            if self.event_sink is not None:
                try:
                    self.event_sink.emit(event)
                except Exception as exc:
                    warnings.append(f"event_sink_error:{exc}")

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(UTC).isoformat()

    @staticmethod
    def _storyboard_sha256(storyboard: Storyboard) -> str:
        canonical = json.dumps(
            storyboard.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
