from __future__ import annotations

from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Any

from heritage_short.application.ports.workflow_engine import (
    WorkflowDagPlan,
    WorkflowDryRunAction,
    WorkflowDryRunPlan,
    WorkflowDryRunRequest,
    WorkflowTask,
    WorkflowTaskCacheDecision,
    WorkflowTaskInclusion,
)
from heritage_short.application.ports.workflow_state import (
    MissingWorkflowStateError,
    WorkflowRunState,
    WorkflowStateStorePort,
)
from heritage_short.domain.models import Storyboard
from heritage_short.domain.references import (
    STYLE_REFERENCE_TASK_ID,
    character_reference_task_id,
    resolve_shot_characters,
)
from heritage_short.workflow.cache import WorkflowCacheStore
from heritage_short.workflow.fingerprint import WorkflowFingerprintBuilder


@dataclass(frozen=True)
class TargetSelection:
    full_run: bool
    target_stages: tuple[str, ...] | None
    target_shots: tuple[str, ...] | None
    target_task_ids: frozenset[str]
    active_task_ids: frozenset[str]
    excluded_task_ids: frozenset[str]
    forced_task_ids: frozenset[str]


class WorkflowDagBuilder:
    """Builds a dependency-aware task graph for Phase 2 media generation."""

    def __init__(
        self,
        cache_root: Path,
        task_version: str = "v1",
        *,
        asset_root: Path | None = None,
        stage_provider_configs: Mapping[str, Mapping[str, Any]] | None = None,
        stage_parameters: Mapping[str, Mapping[str, Any]] | None = None,
        stage_tool_versions: Mapping[str, Mapping[str, str]] | None = None,
        music_selection_lookup: Callable[[str], str | None] | None = None,
    ) -> None:
        self.cache_store = WorkflowCacheStore(cache_root=cache_root)
        self.fingerprint_builder = WorkflowFingerprintBuilder(
            task_version=task_version,
            asset_root=asset_root,
            stage_provider_configs=stage_provider_configs,
            stage_parameters=stage_parameters,
            stage_tool_versions=stage_tool_versions,
            music_selection_lookup=music_selection_lookup,
        )

    def build_plan(self, storyboard: Storyboard) -> WorkflowDagPlan:
        tasks = self._build_tasks(storyboard)
        self._validate_no_duplicate_task_ids(tasks)
        ordered_task_ids = self._topological_order(tasks)
        tasks_by_id = {task.task_id: task for task in tasks}
        ordered_tasks = tuple(tasks_by_id[task_id] for task_id in ordered_task_ids)
        return WorkflowDagPlan(tasks=ordered_tasks)

    def resolve_target_selection(
        self,
        storyboard: Storyboard,
        dag: WorkflowDagPlan,
        *,
        target_stages: Sequence[str] | None = None,
        target_shots: Sequence[str] | None = None,
        full_run: bool | None = None,
        force: bool = False,
        force_stages: Sequence[str] = (),
        force_shots: Sequence[str] = (),
        force_task_ids: Sequence[str] = (),
    ) -> TargetSelection:
        known_stages = {task.stage for task in dag.tasks}
        known_shots = {shot.shot_id for shot in storyboard.shots}
        known_task_ids = {task.task_id for task in dag.tasks}

        if full_run is True and (target_stages is not None or target_shots is not None):
            raise ValueError("Cannot specify target_stages or target_shots when full_run=True.")
        if full_run is False and target_stages is None and target_shots is None:
            raise ValueError("Targeted execution requires non-empty target_stages or target_shots.")
        if target_stages is not None and len(target_stages) == 0:
            raise ValueError("target_stages must not be empty when explicitly provided.")
        if target_shots is not None and len(target_shots) == 0:
            raise ValueError("target_shots must not be empty when explicitly provided.")

        normalized_stages = (
            tuple(dict.fromkeys(target_stages)) if target_stages is not None else None
        )
        normalized_shots = (
            tuple(dict.fromkeys(target_shots)) if target_shots is not None else None
        )

        if normalized_stages is not None:
            unknown_stages = set(normalized_stages) - known_stages
            if unknown_stages:
                raise ValueError(f"Unknown target stage(s): {', '.join(sorted(unknown_stages))}")
        if normalized_shots is not None:
            unknown_shots = set(normalized_shots) - known_shots
            if unknown_shots:
                raise ValueError(f"Unknown target shot(s): {', '.join(sorted(unknown_shots))}")

        unknown_force_stages = set(force_stages) - known_stages
        if unknown_force_stages:
            raise ValueError(
                f"Unknown force stage(s): {', '.join(sorted(unknown_force_stages))}"
            )
        unknown_force_shots = set(force_shots) - known_shots
        if unknown_force_shots:
            raise ValueError(f"Unknown force shot(s): {', '.join(sorted(unknown_force_shots))}")
        unknown_force_tasks = set(force_task_ids) - known_task_ids
        if unknown_force_tasks:
            raise ValueError(
                f"Unknown force task_id(s): {', '.join(sorted(unknown_force_tasks))}"
            )

        is_full = normalized_stages is None and normalized_shots is None
        if is_full:
            selected_ids = {task.task_id for task in dag.tasks}
        elif normalized_stages is not None and normalized_shots is None:
            selected_ids = {task.task_id for task in dag.tasks if task.stage in normalized_stages}
        elif normalized_stages is None and normalized_shots is not None:
            selected_ids = {task.task_id for task in dag.tasks if task.shot_id in normalized_shots}
        else:
            assert normalized_stages is not None and normalized_shots is not None
            selected_ids = {
                task.task_id
                for task in dag.tasks
                if task.stage in normalized_stages and task.shot_id in normalized_shots
            }

        if not selected_ids:
            raise ValueError("Target selection matched zero workflow tasks.")

        tasks_by_id = {task.task_id: task for task in dag.tasks}
        active_ids: set[str] = set()
        queue = deque(selected_ids)
        while queue:
            current_id = queue.popleft()
            if current_id in active_ids:
                continue
            active_ids.add(current_id)
            for dep in tasks_by_id[current_id].dependencies:
                if dep not in active_ids:
                    queue.append(dep)

        excluded_ids = known_task_ids - active_ids

        forced_ids: set[str] = set()
        if force:
            forced_ids.update(selected_ids)
        for task in dag.tasks:
            if task.task_id not in active_ids:
                continue
            if (
                task.stage in force_stages
                or (task.shot_id is not None and task.shot_id in force_shots)
                or task.task_id in force_task_ids
            ):
                forced_ids.add(task.task_id)

        return TargetSelection(
            full_run=is_full,
            target_stages=normalized_stages,
            target_shots=normalized_shots,
            target_task_ids=frozenset(selected_ids),
            active_task_ids=frozenset(active_ids),
            excluded_task_ids=frozenset(excluded_ids),
            forced_task_ids=frozenset(forced_ids),
        )

    @staticmethod
    def downstream_dependents(dag: WorkflowDagPlan, seed_task_ids: set[str]) -> set[str]:
        reverse_deps: dict[str, list[str]] = {task.task_id: [] for task in dag.tasks}
        for task in dag.tasks:
            for dep in task.dependencies:
                reverse_deps[dep].append(task.task_id)

        visited: set[str] = set()
        queue = deque(seed_task_ids)
        while queue:
            current = queue.popleft()
            if current in visited:
                continue
            visited.add(current)
            for child in reverse_deps.get(current, ()):
                if child not in visited:
                    queue.append(child)
        return visited

    def resolve_resume_selection(
        self,
        storyboard: Storyboard,
        dag: WorkflowDagPlan,
        persisted_state: WorkflowRunState,
        *,
        target_stages: Sequence[str] | None = None,
        target_shots: Sequence[str] | None = None,
        full_run: bool | None = None,
        force: bool = False,
        force_stages: Sequence[str] = (),
        force_shots: Sequence[str] = (),
        force_task_ids: Sequence[str] = (),
    ) -> TargetSelection:
        prior_selection = self.resolve_target_selection(
            storyboard,
            dag,
            target_stages=persisted_state.target_stages,
            target_shots=persisted_state.target_shots,
            full_run=persisted_state.full_run,
        )
        if target_stages is None and target_shots is None and full_run is None:
            return self.resolve_target_selection(
                storyboard,
                dag,
                target_stages=persisted_state.target_stages,
                target_shots=persisted_state.target_shots,
                full_run=persisted_state.full_run,
                force=force,
                force_stages=force_stages,
                force_shots=force_shots,
                force_task_ids=force_task_ids,
            )

        requested_selection = self.resolve_target_selection(
            storyboard,
            dag,
            target_stages=target_stages,
            target_shots=target_shots,
            full_run=full_run,
            force=force,
            force_stages=force_stages,
            force_shots=force_shots,
            force_task_ids=force_task_ids,
        )
        if not prior_selection.target_task_ids.issubset(requested_selection.target_task_ids):
            missing = sorted(
                prior_selection.target_task_ids - requested_selection.target_task_ids
            )
            raise ValueError(
                "Cannot narrow targets during resume; missing prior targets: "
                + ", ".join(missing)
            )
        return requested_selection

    def build_dry_run(
        self,
        storyboard: Storyboard,
        request: WorkflowDryRunRequest | None = None,
        *,
        state_store: WorkflowStateStorePort | None = None,
    ) -> WorkflowDryRunPlan:
        dag = self.build_plan(storyboard)
        req = request or WorkflowDryRunRequest()

        persisted_state: WorkflowRunState | None = None
        if req.resume_run_id is not None:
            if state_store is None:
                raise MissingWorkflowStateError(
                    "Cannot dry-run resume without a configured workflow state store."
                )
            persisted_state = state_store.load_run_state(req.resume_run_id)
            if persisted_state is None:
                raise MissingWorkflowStateError(
                    f"No persisted workflow state found for run '{req.resume_run_id}'."
                )
            selection = self.resolve_resume_selection(
                storyboard,
                dag,
                persisted_state,
                target_stages=req.target_stages,
                target_shots=req.target_shots,
                full_run=req.full_run,
                force=req.force,
                force_stages=req.force_stages,
                force_shots=req.force_shots,
                force_task_ids=req.force_task_ids,
            )
        else:
            selection = self.resolve_target_selection(
                storyboard,
                dag,
                target_stages=req.target_stages,
                target_shots=req.target_shots,
                full_run=req.full_run,
                force=req.force,
                force_stages=req.force_stages,
                force_shots=req.force_shots,
                force_task_ids=req.force_task_ids,
            )

        dependency_output_hashes: dict[str, str] = {}
        dependency_miss_state: dict[str, bool] = {}
        decisions: list[WorkflowTaskCacheDecision] = []

        for task in dag.tasks:
            if task.task_id in selection.excluded_task_ids:
                decisions.append(
                    WorkflowTaskCacheDecision(
                        task_id=task.task_id,
                        stage=task.stage,
                        shot_id=task.shot_id,
                        fingerprint=None,
                        cache_status="excluded",
                        reason="excluded_outside_target_scope",
                        inclusion="excluded",
                        action="skip_excluded",
                    )
                )
                continue

            inclusion: WorkflowTaskInclusion = (
                "target" if task.task_id in selection.target_task_ids else "dependency"
            )
            upstream_hashes = {
                dependency: dependency_output_hashes.get(dependency, "MISSING")
                for dependency in task.dependencies
            }
            upstream_dependency_changed = any(
                dependency_miss_state.get(dependency, True)
                for dependency in task.dependencies
            )

            fingerprint_result = self.fingerprint_builder.build(
                storyboard=storyboard,
                task=task,
                upstream_artifact_hashes=upstream_hashes,
            )

            if task.task_id in selection.forced_task_ids:
                dependency_output_hashes[task.task_id] = "PENDING_REGEN"
                dependency_miss_state[task.task_id] = True
                decisions.append(
                    WorkflowTaskCacheDecision(
                        task_id=task.task_id,
                        stage=task.stage,
                        shot_id=task.shot_id,
                        fingerprint=fingerprint_result.fingerprint,
                        cache_status="forced",
                        reason="forced_by_request",
                        inclusion=inclusion,
                        action="execute",
                    )
                )
                continue

            cache_decision = self.cache_store.evaluate_fingerprint(
                task_id=task.task_id,
                fingerprint=fingerprint_result.fingerprint,
            )

            prior_record = (
                persisted_state.tasks.get(task.task_id)
                if persisted_state is not None
                else None
            )

            if prior_record is not None and prior_record.status == "running":
                cache_status = "miss"
                reason = "resume_interrupted_task"
                action: WorkflowDryRunAction = "execute"
                dependency_output_hashes[task.task_id] = "PENDING_REGEN"
                dependency_miss_state[task.task_id] = True
            elif prior_record is not None and prior_record.status in ("failed", "skipped"):
                cache_status = "miss"
                reason = "resume_failed_or_skipped"
                action = "execute"
                dependency_output_hashes[task.task_id] = "PENDING_REGEN"
                dependency_miss_state[task.task_id] = True
            elif (
                prior_record is not None
                and prior_record.status in ("succeeded", "cached")
                and prior_record.fingerprint != fingerprint_result.fingerprint
            ):
                cache_status = "miss"
                reason = "resume_stale_fingerprint"
                action = "execute"
                dependency_output_hashes[task.task_id] = "PENDING_REGEN"
                dependency_miss_state[task.task_id] = True
            elif cache_decision.cache_status == "hit" and cache_decision.manifest is not None:
                cache_status = "hit"
                reason = (
                    "resumed_valid_cache"
                    if prior_record is not None
                    and prior_record.status in ("succeeded", "cached")
                    else cache_decision.reason
                )
                action = "reuse_cache"
                dependency_output_hashes[task.task_id] = (
                    cache_decision.manifest.output_bundle_hash
                )
                dependency_miss_state[task.task_id] = False
            else:
                cache_status = cache_decision.cache_status
                if cache_decision.reason.startswith("invalid_"):
                    reason = cache_decision.reason
                else:
                    reason = self.cache_store.summarize_miss_reason(
                        task=task,
                        candidate_input=fingerprint_result.fingerprint_input,
                        upstream_dependency_changed=upstream_dependency_changed,
                    )
                action = "execute"
                dependency_output_hashes[task.task_id] = "PENDING_REGEN"
                dependency_miss_state[task.task_id] = True

            decisions.append(
                WorkflowTaskCacheDecision(
                    task_id=task.task_id,
                    stage=task.stage,
                    shot_id=task.shot_id,
                    fingerprint=fingerprint_result.fingerprint,
                    cache_status=cache_status,
                    reason=reason,
                    inclusion=inclusion,
                    action=action,
                )
            )

        return WorkflowDryRunPlan(dag=dag, decisions=tuple(decisions))

    def _build_tasks(self, storyboard: Storyboard) -> list[WorkflowTask]:
        ordered_shots = sorted(storyboard.shots, key=lambda shot: shot.sequence)
        tasks: list[WorkflowTask] = [
            WorkflowTask(
                task_id="global.validate_storyboard",
                stage="validate_storyboard",
                shot_id=None,
                dependencies=(),
            ),
            WorkflowTask(
                task_id=STYLE_REFERENCE_TASK_ID,
                stage="prepare_reference_sheet",
                shot_id=None,
                dependencies=("global.validate_storyboard",),
            ),
            *[
                WorkflowTask(
                    task_id=character_reference_task_id(char.character_id),
                    stage="prepare_reference_sheet",
                    shot_id=None,
                    dependencies=("global.validate_storyboard",),
                )
                for char in storyboard.characters
            ],
            WorkflowTask(
                task_id="global.generate_music_candidates",
                stage="generate_music_candidates",
                shot_id=None,
                dependencies=("global.validate_storyboard",),
            ),
            WorkflowTask(
                task_id="global.select_music_candidate",
                stage="select_music_candidate",
                shot_id=None,
                dependencies=("global.generate_music_candidates",),
            ),
        ]

        for shot in ordered_shots:
            resolved_chars = resolve_shot_characters(storyboard, shot)
            keyframe_deps = (
                STYLE_REFERENCE_TASK_ID,
                *(character_reference_task_id(char.character_id) for char in resolved_chars),
            )
            keyframe_task = WorkflowTask(
                task_id=f"shot.{shot.shot_id}.generate_keyframe",
                stage="generate_keyframe",
                shot_id=shot.shot_id,
                dependencies=keyframe_deps,
            )
            video_task = WorkflowTask(
                task_id=f"shot.{shot.shot_id}.generate_motion_video",
                stage="generate_motion_video",
                shot_id=shot.shot_id,
                dependencies=(keyframe_task.task_id,),
            )
            narration_task = WorkflowTask(
                task_id=f"shot.{shot.shot_id}.generate_narration",
                stage="generate_narration",
                shot_id=shot.shot_id,
                dependencies=("global.validate_storyboard",),
            )
            subtitle_task = WorkflowTask(
                task_id=f"shot.{shot.shot_id}.build_subtitle_timing",
                stage="build_subtitle_timing",
                shot_id=shot.shot_id,
                dependencies=(narration_task.task_id,),
            )
            tasks.extend([keyframe_task, video_task, narration_task, subtitle_task])

        assembly_dependencies = [
            "global.select_music_candidate",
            *[f"shot.{shot.shot_id}.generate_motion_video" for shot in ordered_shots],
            *[f"shot.{shot.shot_id}.build_subtitle_timing" for shot in ordered_shots],
        ]
        tasks.append(
            WorkflowTask(
                task_id="global.assemble_final",
                stage="assemble_final",
                shot_id=None,
                dependencies=tuple(assembly_dependencies),
            )
        )

        return tasks

    @staticmethod
    def _validate_no_duplicate_task_ids(tasks: list[WorkflowTask]) -> None:
        seen: set[str] = set()
        duplicates: set[str] = set()
        for task in tasks:
            if task.task_id in seen:
                duplicates.add(task.task_id)
            seen.add(task.task_id)
        if duplicates:
            duplicate_ids = ", ".join(sorted(duplicates))
            raise ValueError(f"Duplicate workflow task IDs are not allowed: {duplicate_ids}")

    @staticmethod
    def _topological_order(tasks: list[WorkflowTask]) -> tuple[str, ...]:
        dependency_map = {
            task.task_id: set(task.dependencies)
            for task in tasks
        }
        try:
            return tuple(TopologicalSorter(dependency_map).static_order())
        except CycleError as exc:
            raise ValueError("Workflow task graph contains dependency cycles") from exc
