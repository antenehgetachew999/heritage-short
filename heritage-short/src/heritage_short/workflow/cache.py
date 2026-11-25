from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote
from uuid import uuid4

from heritage_short.application.ports.workflow_engine import WorkflowTask
from heritage_short.application.ports.workflow_state import ConcurrentCacheAccessError
from heritage_short.workflow.fingerprint import WorkflowFingerprintInput

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

_CACHE_LOCKS_GUARD = threading.Lock()
_CACHE_SHARED_COUNTS: dict[str, int] = {}
_CACHE_EXCLUSIVE_ACTIVE: set[str] = set()


@dataclass(frozen=True)
class CachedOutputArtifact:
    path: str
    sha256: str
    size_bytes: int


@dataclass(frozen=True)
class WorkflowCacheManifest:
    task_id: str
    stage: str
    shot_id: str | None
    fingerprint: str
    fingerprint_input: WorkflowFingerprintInput
    input_summary: dict[str, Any]
    output_artifacts: tuple[CachedOutputArtifact, ...]
    output_bundle_hash: str
    created_at: str


@dataclass(frozen=True)
class WorkflowCacheDecision:
    cache_status: str
    reason: str
    manifest: WorkflowCacheManifest | None


class WorkflowCacheStore:
    def __init__(self, cache_root: Path) -> None:
        self.cache_root = cache_root.resolve()

    def task_cache_dir(self, task_id: str) -> Path:
        return self.cache_root / self._task_dir_name(task_id)

    def fingerprint_cache_dir(self, task_id: str, fingerprint: str) -> Path:
        return self.task_cache_dir(task_id) / fingerprint

    @contextmanager
    def acquire_shared_lock(self) -> Iterator[None]:
        """Acquire a non-exclusive shared cache lock for active workflow runs."""
        key = str(self.cache_root)
        with _CACHE_LOCKS_GUARD:
            if key in _CACHE_EXCLUSIVE_ACTIVE:
                raise ConcurrentCacheAccessError(
                    "Global cache invalidation is currently in progress."
                )
            _CACHE_SHARED_COUNTS[key] = _CACHE_SHARED_COUNTS.get(key, 0) + 1

        self.cache_root.mkdir(parents=True, exist_ok=True)
        lock_path = self.cache_root / ".cache.lock"
        lock_fd: int | None = None
        try:
            lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
            if fcntl is not None:
                try:
                    fcntl.flock(lock_fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    raise ConcurrentCacheAccessError(
                        "Global cache invalidation is currently in progress in another process."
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
            with _CACHE_LOCKS_GUARD:
                count = _CACHE_SHARED_COUNTS.get(key, 1) - 1
                if count <= 0:
                    _CACHE_SHARED_COUNTS.pop(key, None)
                else:
                    _CACHE_SHARED_COUNTS[key] = count

    @contextmanager
    def acquire_exclusive_lock(self) -> Iterator[None]:
        """Acquire an exclusive non-blocking lock for global cache invalidation."""
        key = str(self.cache_root)
        with _CACHE_LOCKS_GUARD:
            if _CACHE_SHARED_COUNTS.get(key, 0) > 0 or key in _CACHE_EXCLUSIVE_ACTIVE:
                raise ConcurrentCacheAccessError(
                    "Cannot invalidate shared cache while workflow runs are active."
                )
            _CACHE_EXCLUSIVE_ACTIVE.add(key)

        self.cache_root.mkdir(parents=True, exist_ok=True)
        lock_path = self.cache_root / ".cache.lock"
        lock_fd: int | None = None
        try:
            lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
            if fcntl is not None:
                try:
                    fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    raise ConcurrentCacheAccessError(
                        "Cannot invalidate shared cache while another process has an active run."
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
            with _CACHE_LOCKS_GUARD:
                _CACHE_EXCLUSIVE_ACTIVE.discard(key)

    def invalidate_task(
        self,
        task_id: str,
        artifacts_root: Path,
        *,
        fingerprint: str | None = None,
    ) -> tuple[int, tuple[Path, ...]]:
        """Remove managed cache manifests and artifacts for a task (or specific fingerprint)."""
        managed_artifacts_root = artifacts_root.resolve()
        safe_task = self._task_dir_name(task_id)
        removed_entries = 0
        removed_paths: list[Path] = []

        if fingerprint is not None:
            cache_targets = [self.fingerprint_cache_dir(task_id, fingerprint)]
            artifact_targets = [managed_artifacts_root / safe_task / fingerprint]
        else:
            task_dir = self.task_cache_dir(task_id)
            if task_dir.exists() and task_dir.is_dir():
                cache_targets = [p for p in task_dir.iterdir() if p.is_dir()]
            else:
                cache_targets = []
            artifact_targets = [managed_artifacts_root / safe_task]

        for cache_target in cache_targets:
            resolved_cache = cache_target.resolve()
            if not resolved_cache.is_relative_to(self.cache_root):
                raise ValueError(f"Refusing to invalidate path outside cache_root: {cache_target}")
            if resolved_cache.exists():
                shutil.rmtree(resolved_cache)
                removed_entries += 1

        if fingerprint is None:
            task_dir = self.task_cache_dir(task_id).resolve()
            if (
                task_dir.is_relative_to(self.cache_root)
                and task_dir.exists()
                and not any(task_dir.iterdir())
            ):
                task_dir.rmdir()

        for artifact_target in artifact_targets:
            resolved_artifact = artifact_target.resolve()
            if not resolved_artifact.is_relative_to(managed_artifacts_root):
                raise ValueError(
                    f"Refusing to remove artifact outside artifacts_root: {artifact_target}"
                )
            if resolved_artifact.exists():
                if resolved_artifact.is_dir():
                    for child in sorted(resolved_artifact.rglob("*")):
                        if child.is_file():
                            removed_paths.append(child)
                    shutil.rmtree(resolved_artifact)
                else:
                    removed_paths.append(resolved_artifact)
                    resolved_artifact.unlink()

        return removed_entries, tuple(removed_paths)

    def write_manifest(
        self,
        task: WorkflowTask,
        fingerprint: str,
        fingerprint_input: WorkflowFingerprintInput,
        input_summary: dict[str, Any],
        output_paths: list[Path],
    ) -> Path:
        if not output_paths:
            raise ValueError("Cannot publish cache manifest without output artifacts")

        output_artifacts = tuple(self._collect_output(path) for path in output_paths)
        bundle_hash = self._bundle_hash(output_artifacts)
        manifest = WorkflowCacheManifest(
            task_id=task.task_id,
            stage=task.stage,
            shot_id=task.shot_id,
            fingerprint=fingerprint,
            fingerprint_input=fingerprint_input,
            input_summary=input_summary,
            output_artifacts=output_artifacts,
            output_bundle_hash=bundle_hash,
            created_at=datetime.now(UTC).isoformat(),
        )

        target_dir = self.fingerprint_cache_dir(task.task_id, fingerprint)
        target_dir.mkdir(parents=True, exist_ok=True)
        target_path = target_dir / "manifest.json"

        existing_manifest = self._read_manifest(target_path)
        if (
            existing_manifest is not None
            and existing_manifest.task_id == task.task_id
            and existing_manifest.fingerprint == fingerprint
            and self._validate_outputs(existing_manifest) is None
        ):
            return target_path

        temp_path = target_dir / f"manifest.{uuid4().hex}.json.tmp"
        payload = json.dumps(self._manifest_to_dict(manifest), indent=2, sort_keys=True)
        temp_path.write_text(payload, encoding="utf-8")

        try:
            if existing_manifest is None and not target_path.exists():
                os.link(temp_path, target_path)
            else:
                temp_path.replace(target_path)
        except FileExistsError:
            pass
        except OSError:
            if not target_path.exists():
                temp_path.replace(target_path)
        finally:
            if temp_path.exists():
                temp_path.unlink()

        return target_path

    def evaluate_fingerprint(self, task_id: str, fingerprint: str) -> WorkflowCacheDecision:
        manifest_path = self.fingerprint_cache_dir(task_id, fingerprint) / "manifest.json"
        if not manifest_path.exists():
            return WorkflowCacheDecision(cache_status="miss", reason="missing_cache", manifest=None)

        manifest = self._read_manifest(manifest_path)
        if manifest is None:
            return WorkflowCacheDecision(
                cache_status="miss",
                reason="invalid_cache_manifest",
                manifest=None,
            )
        if manifest.task_id != task_id or manifest.fingerprint != fingerprint:
            return WorkflowCacheDecision(
                cache_status="miss",
                reason="invalid_cache_manifest",
                manifest=None,
            )

        validation_reason = self._validate_outputs(manifest)
        if validation_reason is None:
            return WorkflowCacheDecision(
                cache_status="hit",
                reason="fingerprint_match",
                manifest=manifest,
            )
        return WorkflowCacheDecision(
            cache_status="miss",
            reason=validation_reason,
            manifest=manifest,
        )

    def latest_valid_manifest(self, task_id: str) -> WorkflowCacheManifest | None:
        manifests: list[WorkflowCacheManifest] = []
        task_dir = self.task_cache_dir(task_id)
        if not task_dir.exists():
            return None
        for fingerprint_dir in task_dir.iterdir():
            if not fingerprint_dir.is_dir():
                continue
            manifest = self._read_manifest(fingerprint_dir / "manifest.json")
            if manifest is None:
                continue
            if self._validate_outputs(manifest) is None:
                manifests.append(manifest)
        if not manifests:
            return None
        manifests.sort(key=lambda item: item.created_at)
        return manifests[-1]

    def summarize_miss_reason(
        self,
        task: WorkflowTask,
        candidate_input: WorkflowFingerprintInput,
        upstream_dependency_changed: bool,
    ) -> str:
        latest = self.latest_valid_manifest(task.task_id)
        if latest is None:
            return "missing_cache"

        prior = latest.fingerprint_input
        if (
            upstream_dependency_changed
            or prior.upstream_artifact_hashes != candidate_input.upstream_artifact_hashes
        ):
            return "changed_upstream_artifact"
        if prior.provider_config != candidate_input.provider_config:
            return "changed_provider_configuration"
        if (
            prior.generation_parameters != candidate_input.generation_parameters
            or prior.seed != candidate_input.seed
        ):
            return "changed_generation_parameters"
        if prior.relevant_inputs != candidate_input.relevant_inputs:
            return "changed_inputs"
        if (
            prior.task_version != candidate_input.task_version
            or prior.tool_versions != candidate_input.tool_versions
        ):
            return "changed_tooling_or_implementation"
        return "fingerprint_mismatch"

    @staticmethod
    def _collect_output(path: Path) -> CachedOutputArtifact:
        content = path.read_bytes()
        return CachedOutputArtifact(
            path=str(path),
            sha256=hashlib.sha256(content).hexdigest(),
            size_bytes=len(content),
        )

    @staticmethod
    def _bundle_hash(output_artifacts: tuple[CachedOutputArtifact, ...]) -> str:
        canonical = json.dumps(
            [
                {
                    "path": artifact.path,
                    "sha256": artifact.sha256,
                    "size_bytes": artifact.size_bytes,
                }
                for artifact in output_artifacts
            ],
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _read_manifest(self, manifest_path: Path) -> WorkflowCacheManifest | None:
        if not manifest_path.exists():
            return None
        try:
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return None

        try:
            fingerprint_input_payload = payload["fingerprint_input"]
            fingerprint_input = WorkflowFingerprintInput(
                task_version=str(fingerprint_input_payload["task_version"]),
                stage=str(fingerprint_input_payload["stage"]),
                task_id=str(fingerprint_input_payload["task_id"]),
                shot_id=(
                    str(fingerprint_input_payload["shot_id"])
                    if fingerprint_input_payload["shot_id"] is not None
                    else None
                ),
                relevant_inputs=dict(fingerprint_input_payload["relevant_inputs"]),
                provider_config=dict(fingerprint_input_payload["provider_config"]),
                generation_parameters=dict(fingerprint_input_payload["generation_parameters"]),
                seed=fingerprint_input_payload["seed"],
                upstream_artifact_hashes=dict(fingerprint_input_payload["upstream_artifact_hashes"]),
                tool_versions=dict(fingerprint_input_payload["tool_versions"]),
            )
            output_artifacts = tuple(
                CachedOutputArtifact(
                    path=str(item["path"]),
                    sha256=str(item["sha256"]),
                    size_bytes=int(item["size_bytes"]),
                )
                for item in payload["output_artifacts"]
            )
            return WorkflowCacheManifest(
                task_id=str(payload["task_id"]),
                stage=str(payload["stage"]),
                shot_id=str(payload["shot_id"]) if payload["shot_id"] is not None else None,
                fingerprint=str(payload["fingerprint"]),
                fingerprint_input=fingerprint_input,
                input_summary=dict(payload["input_summary"]),
                output_artifacts=output_artifacts,
                output_bundle_hash=str(payload["output_bundle_hash"]),
                created_at=str(payload["created_at"]),
            )
        except (KeyError, TypeError, ValueError):
            return None

    @staticmethod
    def _manifest_to_dict(manifest: WorkflowCacheManifest) -> dict[str, Any]:
        return {
            "task_id": manifest.task_id,
            "stage": manifest.stage,
            "shot_id": manifest.shot_id,
            "fingerprint": manifest.fingerprint,
            "fingerprint_input": {
                "task_version": manifest.fingerprint_input.task_version,
                "stage": manifest.fingerprint_input.stage,
                "task_id": manifest.fingerprint_input.task_id,
                "shot_id": manifest.fingerprint_input.shot_id,
                "relevant_inputs": manifest.fingerprint_input.relevant_inputs,
                "provider_config": manifest.fingerprint_input.provider_config,
                "generation_parameters": manifest.fingerprint_input.generation_parameters,
                "seed": manifest.fingerprint_input.seed,
                "upstream_artifact_hashes": manifest.fingerprint_input.upstream_artifact_hashes,
                "tool_versions": manifest.fingerprint_input.tool_versions,
            },
            "input_summary": manifest.input_summary,
            "output_artifacts": [
                {
                    "path": artifact.path,
                    "sha256": artifact.sha256,
                    "size_bytes": artifact.size_bytes,
                }
                for artifact in manifest.output_artifacts
            ],
            "output_bundle_hash": manifest.output_bundle_hash,
            "created_at": manifest.created_at,
        }

    @classmethod
    def _validate_outputs(cls, manifest: WorkflowCacheManifest) -> str | None:
        if not manifest.output_artifacts:
            return "invalid_output_metadata"
        for artifact in manifest.output_artifacts:
            path = Path(artifact.path)
            if not path.exists() or not path.is_file():
                return "invalid_output_missing"
            content = path.read_bytes()
            actual_hash = hashlib.sha256(content).hexdigest()
            if actual_hash != artifact.sha256:
                return "invalid_output_hash_mismatch"
            if len(content) != artifact.size_bytes:
                return "invalid_output_size_mismatch"
        expected_bundle_hash = cls._bundle_hash(manifest.output_artifacts)
        if expected_bundle_hash != manifest.output_bundle_hash:
            return "invalid_output_bundle_hash_mismatch"
        return None

    @staticmethod
    def _task_dir_name(task_id: str) -> str:
        return quote(task_id, safe="._-")
