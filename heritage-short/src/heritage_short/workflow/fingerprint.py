from __future__ import annotations

import hashlib
import json
import platform
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from heritage_short.application.ports.workflow_engine import WorkflowTask
from heritage_short.domain.models import CharacterDefinition, Shot, Storyboard
from heritage_short.domain.references import (
    STYLE_REFERENCE_ID,
    parse_character_id_from_task_id,
    resolve_shot_characters,
)

GENERATIVE_STAGES = frozenset(
    {
        "prepare_reference_sheet",
        "generate_keyframe",
        "generate_motion_video",
        "generate_music_candidates",
    }
)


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
    def __init__(
        self,
        task_version: str = "v1",
        *,
        asset_root: Path | None = None,
        stage_provider_configs: Mapping[str, Mapping[str, Any]] | None = None,
        stage_parameters: Mapping[str, Mapping[str, Any]] | None = None,
        stage_tool_versions: Mapping[str, Mapping[str, str]] | None = None,
        music_selection_lookup: Callable[[str], str | None] | None = None,
    ) -> None:
        self.task_version = task_version
        self.asset_root = (asset_root or Path.cwd()).resolve()
        self.stage_provider_configs = {
            stage: dict(cfg) for stage, cfg in (stage_provider_configs or {}).items()
        }
        self.stage_parameters = {
            stage: dict(params) for stage, params in (stage_parameters or {}).items()
        }
        self.stage_tool_versions = {
            stage: dict(versions) for stage, versions in (stage_tool_versions or {}).items()
        }
        self.music_selection_lookup = music_selection_lookup

    def build(
        self,
        storyboard: Storyboard,
        task: WorkflowTask,
        upstream_artifact_hashes: dict[str, str],
    ) -> WorkflowFingerprintResult:
        shot = self._find_shot(storyboard, task.shot_id)
        relevant_inputs = self._relevant_inputs(storyboard, task, shot)
        provider_config = self._provider_config(task, shot)
        generation_parameters = self._generation_parameters(storyboard, task, shot)
        seed = self._seed_for_task(task, shot)
        tool_versions = {
            "python": platform.python_version(),
            "workflow_fingerprint": self.task_version,
        }
        if task.stage in self.stage_tool_versions:
            tool_versions.update(self.stage_tool_versions[task.stage])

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
            tool_versions=tool_versions,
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

    def _hash_reference_asset(self, character: CharacterDefinition) -> dict[str, Any]:
        if character.reference_asset is None:
            return {
                "character_id": character.character_id,
                "reference_asset": None,
                "sha256": None,
            }
        raw_path = Path(character.reference_asset)
        resolved = raw_path if raw_path.is_absolute() else (self.asset_root / raw_path).resolve()
        if resolved.exists() and resolved.is_file():
            digest = hashlib.sha256(resolved.read_bytes()).hexdigest()
        else:
            digest = "MISSING"
        return {
            "character_id": character.character_id,
            "reference_asset": character.reference_asset,
            "sha256": digest,
        }

    def _relevant_inputs(
        self,
        storyboard: Storyboard,
        task: WorkflowTask,
        shot: Shot | None,
    ) -> dict[str, Any]:
        ordered_shots = sorted(storyboard.shots, key=lambda item: item.sequence)
        if task.stage == "validate_storyboard":
            return {
                "schema_version": storyboard.schema_version,
                "shot_ids": [item.shot_id for item in ordered_shots],
                "sequence": [item.sequence for item in ordered_shots],
            }
        if task.stage == "prepare_reference_sheet":
            char_id = parse_character_id_from_task_id(task.task_id)
            if char_id is not None:
                char = next(
                    (item for item in storyboard.characters if item.character_id == char_id),
                    None,
                )
                if char is None:
                    return {"reference_kind": "character", "character_id": char_id}
                return {
                    "reference_kind": "character",
                    "reference_id": f"character:{char.character_id}",
                    "character_id": char.character_id,
                    "name": char.name,
                    "description": char.description,
                    **self._hash_reference_asset(char),
                }
            return {
                "reference_kind": "style",
                "reference_id": STYLE_REFERENCE_ID,
                "visual_style": storyboard.global_style.visual_style,
                "continuity_notes": storyboard.global_style.continuity_notes,
            }
        if task.stage == "generate_music_candidates":
            return {
                "music": storyboard.music.model_dump(mode="json"),
                "shot_music_cues": [
                    {"shot_id": item.shot_id, "music_cue": item.music_cue}
                    for item in ordered_shots
                    if item.music_cue is not None
                ],
            }
        if task.stage == "select_music_candidate":
            selected_id = (
                self.music_selection_lookup(storyboard.project.project_id)
                if self.music_selection_lookup is not None
                else None
            )
            return {
                "selection_mode": (
                    "explicit_cli" if selected_id is not None else "first_valid_candidate"
                ),
                "selected_candidate_id": selected_id,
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
                    "shot_edit_order": [
                        {
                            "shot_id": item.shot_id,
                            "sequence": item.sequence,
                            "intended_duration_sec": item.intended_duration_sec,
                        }
                        for item in ordered_shots
                    ],
                    "narration_language": storyboard.narration.language,
                    "subtitle_strategy": storyboard.subtitles.english_strategy,
                    "music_mode": storyboard.music.mode,
                    "music_target_duration_sec": storyboard.music.target_duration_sec,
                }
            return {}
        if task.stage == "generate_keyframe":
            resolved_chars = resolve_shot_characters(storyboard, shot)
            return {
                "shot_id": shot.shot_id,
                "visual_description": shot.visual_description,
                "image_prompt": shot.image_prompt,
                "negative_prompt": shot.negative_prompt,
                "visual_style": storyboard.global_style.visual_style,
                "continuity_notes": storyboard.global_style.continuity_notes,
                "characters": [
                    {
                        "character_id": char.character_id,
                        "name": char.name,
                        "description": char.description,
                    }
                    for char in resolved_chars
                ],
                "reference_assets": [
                    self._hash_reference_asset(char) for char in resolved_chars
                ],
            }
        if task.stage == "generate_motion_video":
            return {
                "shot_id": shot.shot_id,
                "motion_prompt": shot.motion_prompt,
                "intended_duration_sec": shot.intended_duration_sec,
            }
        if task.stage == "generate_narration":
            return {
                "shot_id": shot.shot_id,
                "narration_text": shot.narration_text,
                "language": storyboard.narration.language,
                "voice": storyboard.narration.voice,
                "style": storyboard.narration.style_instructions,
                "pronunciation_notes": storyboard.narration.pronunciation_notes,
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

    def _provider_config(
        self,
        task: WorkflowTask,
        shot: Shot | None,
    ) -> dict[str, Any]:
        config: dict[str, Any] = dict(
            self.stage_provider_configs.get(
                task.stage,
                {"provider": "unconfigured", "model": "unconfigured"},
            )
        )
        if shot is not None:
            provider_data = shot.overrides.get("providers")
            if isinstance(provider_data, dict):
                stage_provider = provider_data.get(task.stage)
                if isinstance(stage_provider, dict):
                    config.update(stage_provider)
        return config

    def _generation_parameters(
        self,
        storyboard: Storyboard,
        task: WorkflowTask,
        shot: Shot | None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if task.stage in GENERATIVE_STAGES:
            params["draft_mode"] = storyboard.generation.draft_mode
        if task.stage in self.stage_parameters:
            params.update(self.stage_parameters[task.stage])
        if shot is not None:
            stage_overrides = shot.overrides.get(task.stage)
            if isinstance(stage_overrides, dict):
                params.update(stage_overrides)
        return params

    def _seed_for_task(self, task: WorkflowTask, shot: Shot | None) -> int | str | None:
        if shot is not None:
            stage_overrides = shot.overrides.get(task.stage)
            if isinstance(stage_overrides, dict):
                seed = stage_overrides.get("seed")
                if isinstance(seed, int | str):
                    return seed
        if task.stage in GENERATIVE_STAGES:
            default_seed = self.stage_parameters.get(task.stage, {}).get("default_seed")
            if isinstance(default_seed, int | str):
                return default_seed
        return None
