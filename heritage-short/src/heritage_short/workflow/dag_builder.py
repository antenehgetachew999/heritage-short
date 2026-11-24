from __future__ import annotations

from graphlib import CycleError, TopologicalSorter
from pathlib import Path

from heritage_short.application.ports.workflow_engine import (
    WorkflowDagPlan,
    WorkflowDryRunPlan,
    WorkflowEnginePort,
    WorkflowTask,
    WorkflowTaskCacheDecision,
)
from heritage_short.domain.models import Storyboard
from heritage_short.workflow.cache import WorkflowCacheStore
from heritage_short.workflow.fingerprint import WorkflowFingerprintBuilder


class WorkflowDagBuilder(WorkflowEnginePort):
    """Builds a dependency-aware task graph for Phase 2 media generation."""

    def __init__(self, cache_root: Path, task_version: str = "v1") -> None:
        self.cache_store = WorkflowCacheStore(cache_root=cache_root)
        self.fingerprint_builder = WorkflowFingerprintBuilder(task_version=task_version)

    def build_plan(self, storyboard: Storyboard) -> WorkflowDagPlan:
        tasks = self._build_tasks(storyboard)
        self._validate_no_duplicate_task_ids(tasks)
        ordered_task_ids = self._topological_order(tasks)
        tasks_by_id = {task.task_id: task for task in tasks}
        ordered_tasks = tuple(tasks_by_id[task_id] for task_id in ordered_task_ids)
        return WorkflowDagPlan(tasks=ordered_tasks)

    def build_dry_run(self, storyboard: Storyboard) -> WorkflowDryRunPlan:
        dag = self.build_plan(storyboard)
        dependency_output_hashes: dict[str, str] = {}
        dependency_miss_state: dict[str, bool] = {}
        decisions: list[WorkflowTaskCacheDecision] = []

        for task in dag.tasks:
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
            cache_decision = self.cache_store.evaluate_fingerprint(
                task_id=task.task_id,
                fingerprint=fingerprint_result.fingerprint,
            )

            if cache_decision.cache_status == "hit" and cache_decision.manifest is not None:
                dependency_output_hashes[task.task_id] = cache_decision.manifest.output_bundle_hash
                dependency_miss_state[task.task_id] = False
                reason = cache_decision.reason
            else:
                if cache_decision.reason.startswith("invalid_"):
                    reason = cache_decision.reason
                else:
                    reason = self.cache_store.summarize_miss_reason(
                        task=task,
                        candidate_input=fingerprint_result.fingerprint_input,
                        upstream_dependency_changed=upstream_dependency_changed,
                    )
                dependency_output_hashes[task.task_id] = "PENDING_REGEN"
                dependency_miss_state[task.task_id] = True

            decisions.append(
                WorkflowTaskCacheDecision(
                    task_id=task.task_id,
                    stage=task.stage,
                    shot_id=task.shot_id,
                    fingerprint=fingerprint_result.fingerprint,
                    cache_status=cache_decision.cache_status,
                    reason=reason,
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
            keyframe_task = WorkflowTask(
                task_id=f"shot.{shot.shot_id}.generate_keyframe",
                stage="generate_keyframe",
                shot_id=shot.shot_id,
                dependencies=("global.validate_storyboard",),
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
