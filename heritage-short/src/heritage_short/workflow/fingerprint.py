from __future__ import annotations

import hashlib
import json
import platform
from dataclasses import dataclass
from typing import Any

from heritage_short.application.ports.workflow_engine import WorkflowTask
from heritage_short.domain.models import Shot, Storyboard


@dataclass(frozen=True)
class WorkflowFingerprintInput:
    task_version: str
    stage: str
    task_id: str
    shot_id: str | None
    relevant_inputs: dict[str, Any]
    provider_config: dict[str, Any]
    generation_parameters: dict[str, Any]
    seed: int | str | None
    upstream_artifact_hashes: dict[str, str]
    tool_versions: dict[str, str]


@dataclass(frozen=True)
class WorkflowFingerprintResult:
    fingerprint: str
    fingerprint_input: WorkflowFingerprintInput


class WorkflowFingerprintBuilder:
    def __init__(self, task_version: str = "v1") -> None:
        self.task_version = task_version

    def build(
        self,
        storyboard: Storyboard,
        task: WorkflowTask,
        upstream_artifact_hashes: dict[str, str],
    ) -> WorkflowFingerprintResult:
        shot = self._find_shot(storyboard, task.shot_id)
        relevant_inputs = self._relevant_inputs(storyboard, task, shot)
        provider_config = self._provider_config(storyboard, task, shot)
        generation_parameters = self._generation_parameters(storyboard, task, shot)
        seed = self._seed_for_task(task, shot)
        fingerprint_input = WorkflowFingerprintInput(
            task_version=self.task_version,
            stage=task.stage,
            task_id=task.task_id,
            shot_id=task.shot_id,
            relevant_inputs=relevant_inputs,
            provider_config=provider_config,
            generation_parameters=generation_parameters,
            seed=seed,
            upstream_artifact_hashes=dict(sorted(upstream_artifact_hashes.items())),
            tool_versions={
                "python": platform.python_version(),
                "workflow_fingerprint": self.task_version,
            },
        )
        canonical_json = json.dumps(
            self._to_canonical_dict(fingerprint_input),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        fingerprint = hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()
        return WorkflowFingerprintResult(
            fingerprint=fingerprint,
            fingerprint_input=fingerprint_input,
        )

    @staticmethod
    def _to_canonical_dict(payload: WorkflowFingerprintInput) -> dict[str, Any]:
        return {
            "task_version": payload.task_version,
            "stage": payload.stage,
            "task_id": payload.task_id,
            "shot_id": payload.shot_id,
            "relevant_inputs": payload.relevant_inputs,
            "provider_config": payload.provider_config,
            "generation_parameters": payload.generation_parameters,
            "seed": payload.seed,
            "upstream_artifact_hashes": payload.upstream_artifact_hashes,
            "tool_versions": payload.tool_versions,
        }

    @staticmethod
    def _find_shot(storyboard: Storyboard, shot_id: str | None) -> Shot | None:
        if shot_id is None:
            return None
        return next((shot for shot in storyboard.shots if shot.shot_id == shot_id), None)

    def _relevant_inputs(
        self,
        storyboard: Storyboard,
        task: WorkflowTask,
        shot: Shot | None,
    ) -> dict[str, Any]:
        if task.stage == "validate_storyboard":
            return {
                "schema_version": storyboard.schema_version,
                "shot_ids": [item.shot_id for item in storyboard.shots],
                "sequence": [item.sequence for item in storyboard.shots],
            }
        if task.stage == "generate_music_candidates":
            return storyboard.music.model_dump(mode="json")
        if task.stage == "select_music_candidate":
            return {
                "selection_mode": "first_valid_candidate",
                "music_mode": storyboard.music.mode,
            }
        if shot is None:
            if task.stage == "assemble_final":
                return {
                    "output_formats": [
                        fmt.model_dump(mode="json")
                        for fmt in storyboard.outputs.formats
                    ],
                    "end_card": storyboard.end_card.model_dump(mode="json"),
                }
            return {}
        if task.stage == "generate_keyframe":
            return {
                "shot_id": shot.shot_id,
                "image_prompt": shot.image_prompt,
                "negative_prompt": shot.negative_prompt,
                "visual_style": storyboard.global_style.visual_style,
                "reference_assets": [char.reference_asset for char in storyboard.characters],
            }
        if task.stage == "generate_motion_video":
            return {
                "shot_id": shot.shot_id,
                "motion_prompt": shot.motion_prompt,
                "intended_duration_sec": shot.intended_duration_sec,
                "output_aspect_ratio": "16:9",
            }
        if task.stage == "generate_narration":
            return {
                "shot_id": shot.shot_id,
                "narration_text": shot.narration_text,
                "language": storyboard.narration.language,
                "voice": storyboard.narration.voice,
                "style": storyboard.narration.style_instructions,
            }
        if task.stage == "build_subtitle_timing":
            subtitle_text = next(
                (
                    line.text
                    for line in storyboard.subtitles.english_subtitles
                    if line.shot_id == shot.shot_id
                ),
                shot.narration_text,
            )
            return {
                "shot_id": shot.shot_id,
                "subtitle_text": subtitle_text,
                "subtitle_strategy": storyboard.subtitles.english_strategy,
            }
        return {}

    @staticmethod
    def _provider_config(
        storyboard: Storyboard,
        task: WorkflowTask,
        shot: Shot | None,
    ) -> dict[str, Any]:
        generation = storyboard.generation.model_dump(mode="json")
        generation_providers = generation.get("providers")
        if isinstance(generation_providers, dict):
            provider_data = generation_providers.get(task.stage)
            if isinstance(provider_data, dict):
                return provider_data

        if shot is not None:
            provider_data = shot.overrides.get("providers")
            if isinstance(provider_data, dict):
                stage_provider = provider_data.get(task.stage)
                if isinstance(stage_provider, dict):
                    return stage_provider

        return {"provider": "unconfigured", "model": "unconfigured"}

    @staticmethod
    def _generation_parameters(
        storyboard: Storyboard,
        task: WorkflowTask,
        shot: Shot | None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if shot is not None:
            stage_overrides = shot.overrides.get(task.stage)
            if isinstance(stage_overrides, dict):
                params.update(stage_overrides)
        generation = storyboard.generation.model_dump(mode="json")
        generation_params = generation.get("parameters")
        if isinstance(generation_params, dict):
            stage_params = generation_params.get(task.stage)
            if isinstance(stage_params, dict):
                params.update(stage_params)
        return params

    @staticmethod
    def _seed_for_task(task: WorkflowTask, shot: Shot | None) -> int | str | None:
        if shot is None:
            return None
        stage_overrides = shot.overrides.get(task.stage)
        if isinstance(stage_overrides, dict):
            seed = stage_overrides.get("seed")
            if isinstance(seed, int | str):
                return seed
        return None
