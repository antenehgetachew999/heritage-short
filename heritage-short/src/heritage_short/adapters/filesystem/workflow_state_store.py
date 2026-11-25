from __future__ import annotations

import json
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal, cast
from urllib.parse import quote
from uuid import uuid4

from heritage_short.application.ports.workflow_engine import (
    WorkflowErrorCategory,
    WorkflowTaskStatus,
)
from heritage_short.application.ports.workflow_state import (
    ConcurrentRunLockError,
    CorruptWorkflowStateError,
    WorkflowEventSinkPort,
    WorkflowRunEvent,
    WorkflowRunState,
    WorkflowRunStatus,
    WorkflowStateStorePort,
    WorkflowTaskStateRecord,
)

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

SUPPORTED_STATE_SCHEMA_VERSION = "1.0.0"
VALID_RUN_STATUSES = frozenset({"running", "completed", "failed", "interrupted"})
VALID_TASK_STATUSES = frozenset(
    {"pending", "running", "succeeded", "cached", "failed", "skipped", "excluded"}
)
VALID_ERROR_CATEGORIES = frozenset({"transient", "permanent"})

_RUN_THREAD_LOCKS_GUARD = threading.Lock()
_RUN_THREAD_LOCKS: dict[tuple[str, str], threading.Lock] = {}


def _get_run_thread_lock(state_root: Path, run_id: str) -> threading.Lock:
    key = (str(state_root.resolve()), run_id)
    with _RUN_THREAD_LOCKS_GUARD:
        lock = _RUN_THREAD_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _RUN_THREAD_LOCKS[key] = lock
        return lock


class FilesystemWorkflowStateStore(WorkflowStateStorePort):
    """Atomic filesystem-backed run state store with single-process-per-run locking."""

    def __init__(self, runtime_dir: Path, artifacts_root: Path | None = None) -> None:
        self.runtime_dir = runtime_dir.resolve()
        self.state_root = (self.runtime_dir / "workflow_state").resolve()
        self.artifacts_root = (
            artifacts_root or (self.runtime_dir / "cache" / "artifacts")
        ).resolve()
        self.state_root.mkdir(parents=True, exist_ok=True)

    def run_state_dir(self, run_id: str) -> Path:
        return self.state_root / quote(run_id, safe="._-")

    def run_state_path(self, run_id: str) -> Path:
        return self.run_state_dir(run_id) / "state.json"

    @contextmanager
    def acquire_run_lock(self, run_id: str) -> Iterator[None]:
        thread_lock = _get_run_thread_lock(self.state_root, run_id)
        if not thread_lock.acquire(blocking=False):
            raise ConcurrentRunLockError(
                f"Workflow run '{run_id}' is already locked by an active execution."
            )

        run_dir = self.run_state_dir(run_id)
        run_dir.mkdir(parents=True, exist_ok=True)
        lock_path = run_dir / "run.lock"
        lock_fd: int | None = None
        try:
            lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
            if fcntl is not None:
                try:
                    fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    raise ConcurrentRunLockError(
                        f"Workflow run '{run_id}' is already locked by another process."
                    ) from exc
            yield
        finally:
            if lock_fd is not None:
                if fcntl is not None:
                    try:
                        fcntl.flock(lock_fd, fcntl.LOCK_UN)
                    except OSError:
                        pass
                try:
                    os.close(lock_fd)
                except OSError:
                    pass
            thread_lock.release()

    def load_run_state(self, run_id: str) -> WorkflowRunState | None:
        run_dir = self.run_state_dir(run_id)
        self._cleanup_abandoned_temps(run_dir)
        state_path = run_dir / "state.json"
        if not state_path.exists():
            return None
        try:
            raw_text = state_path.read_text(encoding="utf-8")
            payload = json.loads(raw_text)
        except (OSError, json.JSONDecodeError) as exc:
            raise CorruptWorkflowStateError(
                f"Malformed workflow state file for run '{run_id}': {exc}"
            ) from exc

        if not isinstance(payload, dict):
            raise CorruptWorkflowStateError(
                f"Workflow state for run '{run_id}' must be a JSON object."
            )
        return self._parse_run_state(payload, expected_run_id=run_id)

    def save_run_state(self, state: WorkflowRunState) -> None:
        run_dir = self.run_state_dir(state.run_id)
        run_dir.mkdir(parents=True, exist_ok=True)
        self._cleanup_abandoned_temps(run_dir)

        for record in state.tasks.values():
            for rel in record.output_paths:
                self._validate_relative_artifact_path(rel)

        payload = self._serialize_run_state(state)
        encoded = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False)
        state_path = run_dir / "state.json"
        temp_path = run_dir / f"state.{uuid4().hex}.json.tmp"
        try:
            with temp_path.open("w", encoding="utf-8") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            temp_path.replace(state_path)
            self._fsync_directory(run_dir)
        finally:
            if temp_path.exists():
                try:
                    temp_path.unlink()
                except OSError:
                    pass

    def resolve_validated_output_path(self, relative_path: str) -> Path:
        return self._validate_relative_artifact_path(relative_path)

    def _validate_relative_artifact_path(self, raw_rel: str) -> Path:
        if not raw_rel or not isinstance(raw_rel, str):
            raise CorruptWorkflowStateError("Persisted output path must be a non-empty string.")
        rel_path = Path(raw_rel)
        if rel_path.is_absolute() or ".." in rel_path.parts:
            raise CorruptWorkflowStateError(
                f"Unsafe persisted output path rejected: {raw_rel!r}"
            )
        resolved = (self.artifacts_root / rel_path).resolve()
        if not resolved.is_relative_to(self.artifacts_root):
            raise CorruptWorkflowStateError(
                f"Persisted output path escapes managed artifacts root: {raw_rel!r}"
            )
        return resolved

    def _parse_run_state(
        self,
        payload: dict[str, Any],
        *,
        expected_run_id: str,
    ) -> WorkflowRunState:
        try:
            schema_version = payload["schema_version"]
            if schema_version != SUPPORTED_STATE_SCHEMA_VERSION:
                raise CorruptWorkflowStateError(
                    f"Unsupported workflow state schema_version: {schema_version!r}"
                )
            run_id = payload["run_id"]
            if run_id != expected_run_id:
                raise CorruptWorkflowStateError(
                    f"Workflow state run_id mismatch: expected {expected_run_id!r}, got {run_id!r}"
                )
            status = payload["status"]
            if status not in VALID_RUN_STATUSES:
                raise CorruptWorkflowStateError(f"Invalid workflow run status: {status!r}")

            raw_tasks = payload["tasks"]
            if not isinstance(raw_tasks, dict):
                raise CorruptWorkflowStateError("Workflow state 'tasks' must be an object.")

            tasks: dict[str, WorkflowTaskStateRecord] = {}
            for task_key, item in raw_tasks.items():
                if not isinstance(item, dict):
                    raise CorruptWorkflowStateError(
                        f"Task state entry {task_key!r} must be an object."
                    )
                task_record = self._parse_task_record(item)
                if task_record.task_id != task_key:
                    raise CorruptWorkflowStateError(
                        f"Task key mismatch: {task_key!r} != {task_record.task_id!r}"
                    )
                tasks[task_key] = task_record

            target_stages_raw = payload.get("target_stages")
            target_shots_raw = payload.get("target_shots")
            forced_raw = payload.get("forced_task_ids", [])
            if target_stages_raw is not None and not isinstance(target_stages_raw, list):
                raise CorruptWorkflowStateError("target_stages must be a list or null.")
            if target_shots_raw is not None and not isinstance(target_shots_raw, list):
                raise CorruptWorkflowStateError("target_shots must be a list or null.")
            if not isinstance(forced_raw, list):
                raise CorruptWorkflowStateError("forced_task_ids must be a list.")

            return WorkflowRunState(
                schema_version=str(schema_version),
                run_id=str(run_id),
                storyboard_sha256=str(payload["storyboard_sha256"]),
                status=cast(WorkflowRunStatus, status),
                pid=int(payload["pid"]) if payload.get("pid") is not None else None,
                resume_count=int(payload.get("resume_count", 0)),
                full_run=bool(payload["full_run"]),
                target_stages=(
                    tuple(str(s) for s in target_stages_raw)
                    if target_stages_raw is not None
                    else None
                ),
                target_shots=(
                    tuple(str(s) for s in target_shots_raw)
                    if target_shots_raw is not None
                    else None
                ),
                forced_task_ids=tuple(str(t) for t in forced_raw),
                created_at=str(payload["created_at"]),
                last_resumed_at=(
                    str(payload["last_resumed_at"])
                    if payload.get("last_resumed_at") is not None
                    else None
                ),
                updated_at=str(payload["updated_at"]),
                tasks=tasks,
            )
        except CorruptWorkflowStateError:
            raise
        except (KeyError, TypeError, ValueError) as exc:
            raise CorruptWorkflowStateError(
                f"Invalid workflow state schema for run '{expected_run_id}': {exc}"
            ) from exc

    def _parse_task_record(self, item: dict[str, Any]) -> WorkflowTaskStateRecord:
        status = item["status"]
        if status not in VALID_TASK_STATUSES:
            raise CorruptWorkflowStateError(f"Invalid task status: {status!r}")
        prior_status = item.get("prior_status")
        if prior_status is not None and prior_status not in VALID_TASK_STATUSES:
            raise CorruptWorkflowStateError(f"Invalid prior_status: {prior_status!r}")
        error_category = item.get("error_category")
        if error_category is not None and error_category not in VALID_ERROR_CATEGORIES:
            raise CorruptWorkflowStateError(f"Invalid error_category: {error_category!r}")

        raw_paths = item.get("output_paths", [])
        if not isinstance(raw_paths, list):
            raise CorruptWorkflowStateError("Task output_paths must be a list.")
        validated_rel_paths: list[str] = []
        for raw_rel in raw_paths:
            self._validate_relative_artifact_path(str(raw_rel))
            validated_rel_paths.append(str(raw_rel))

        return WorkflowTaskStateRecord(
            task_id=str(item["task_id"]),
            stage=str(item["stage"]),
            shot_id=str(item["shot_id"]) if item.get("shot_id") is not None else None,
            status=cast(WorkflowTaskStatus, status),
            fingerprint=str(item["fingerprint"]) if item.get("fingerprint") is not None else None,
            output_bundle_hash=(
                str(item["output_bundle_hash"])
                if item.get("output_bundle_hash") is not None
                else None
            ),
            output_paths=tuple(validated_rel_paths),
            attempts=int(item["attempts"]),
            total_attempts=int(item.get("total_attempts", item["attempts"])),
            cache_hit=bool(item["cache_hit"]),
            prior_status=cast(WorkflowTaskStatus | None, prior_status),
            started_at=str(item["started_at"]) if item.get("started_at") is not None else None,
            updated_at=str(item["updated_at"]) if item.get("updated_at") is not None else None,
            error=str(item["error"]) if item.get("error") is not None else None,
            error_category=cast(WorkflowErrorCategory | None, error_category),
        )

    @staticmethod
    def _serialize_run_state(state: WorkflowRunState) -> dict[str, Any]:
        return {
            "schema_version": state.schema_version,
            "run_id": state.run_id,
            "storyboard_sha256": state.storyboard_sha256,
            "status": state.status,
            "pid": state.pid,
            "resume_count": state.resume_count,
            "full_run": state.full_run,
            "target_stages": list(state.target_stages) if state.target_stages is not None else None,
            "target_shots": list(state.target_shots) if state.target_shots is not None else None,
            "forced_task_ids": list(state.forced_task_ids),
            "created_at": state.created_at,
            "last_resumed_at": state.last_resumed_at,
            "updated_at": state.updated_at,
            "tasks": {
                task_id: {
                    "task_id": rec.task_id,
                    "stage": rec.stage,
                    "shot_id": rec.shot_id,
                    "status": rec.status,
                    "fingerprint": rec.fingerprint,
                    "output_bundle_hash": rec.output_bundle_hash,
                    "output_paths": list(rec.output_paths),
                    "attempts": rec.attempts,
                    "total_attempts": rec.total_attempts,
                    "cache_hit": rec.cache_hit,
                    "prior_status": rec.prior_status,
                    "started_at": rec.started_at,
                    "updated_at": rec.updated_at,
                    "error": rec.error,
                    "error_category": rec.error_category,
                }
                for task_id, rec in sorted(state.tasks.items())
            },
        }

    @staticmethod
    def _cleanup_abandoned_temps(run_dir: Path) -> None:
        if not run_dir.exists():
            return
        for tmp_file in run_dir.glob("state.*.json.tmp"):
            try:
                tmp_file.unlink()
            except OSError:
                pass

    @staticmethod
    def _fsync_directory(directory: Path) -> None:
        try:
            dir_fd = os.open(directory, os.O_RDONLY)
        except (OSError, AttributeError):
            return
        try:
            os.fsync(dir_fd)
        except OSError:
            pass
        finally:
            try:
                os.close(dir_fd)
            except OSError:
                pass


# Keep unused Literal import check happy if needed by typing
_UNUSED: type[WorkflowEventSinkPort] | type[WorkflowRunEvent] | type[Literal["ok"]] | None = None
