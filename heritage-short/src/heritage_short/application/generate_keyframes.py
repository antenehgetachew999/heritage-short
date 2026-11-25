from __future__ import annotations

import hashlib
import json
import struct
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from heritage_short.application.ports.workflow_engine import (
    PermanentTaskError,
    WorkflowEnginePort,
    WorkflowExecutionRequest,
    WorkflowExecutionResult,
    WorkflowTaskContext,
    WorkflowTaskHandler,
    WorkflowTaskOutput,
)
from heritage_short.domain.models import CharacterDefinition, Shot, Storyboard
from heritage_short.domain.references import (
    STYLE_REFERENCE_ID,
    STYLE_REFERENCE_TASK_ID,
    character_reference_task_id,
    parse_character_id_from_task_id,
    resolve_shot_characters,
)
from heritage_short.ports.image_generator import ImageGenerationRequest, ImageGeneratorPort
from heritage_short.ports.video_generator import (
    ValidatedVideoMetadata,
    VideoGenerationRequest,
    VideoGenerationResult,
    VideoGeneratorPort,
)

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
AI_DISCLOSURE_TEXT = (
    "AI-generated visual interpretation; not an archival or historical photograph."
)


@dataclass(frozen=True)
class ImageGenerationDefaults:
    provider: str
    width: int = 512
    height: int = 512
    num_inference_steps: int = 25
    guidance_scale: float = 7.5
    default_seed: int | None = 42
    default_negative_prompt: str | None = None
    conditioning_mode: str = "none"
    reference_style_fidelity: float = 0.5
    conditioning_fallback: str = "fail"


def build_style_reference_prompt(storyboard: Storyboard) -> str:
    """Build a deterministic prompt for the global visual-style reference sheet."""
    visual_style = storyboard.global_style.visual_style.strip()
    continuity = storyboard.global_style.continuity_notes.strip()
    if not visual_style and not continuity:
        return ""
    parts = [
        "visual style reference sheet",
        visual_style,
        continuity,
        "consistent color palette, lighting, and atmosphere",
    ]
    return ", ".join(part for part in parts if part)


def build_character_reference_prompt(character: CharacterDefinition) -> str:
    """Build a deterministic prompt for a character reference sheet without fabricating details."""
    name = character.name.strip()
    description = character.description.strip()
    if not name or not description:
        return ""
    return (
        f"character reference sheet, {name}, {description}, "
        "clear portrait and full-body proportions, neutral background, consistent appearance"
    )


def build_keyframe_prompt(
    storyboard: Storyboard,
    shot: Shot,
    *,
    characters: Sequence[CharacterDefinition] | None = None,
) -> str:
    """Build a deterministic shot prompt from visual_description, direction, style, and cast."""
    parts: list[str] = [shot.visual_description.strip()]
    image_prompt = shot.image_prompt.strip()
    if image_prompt and image_prompt.lower() != shot.visual_description.strip().lower():
        parts.append(image_prompt)
    if storyboard.global_style.visual_style.strip():
        parts.append(storyboard.global_style.visual_style.strip())
    if storyboard.global_style.continuity_notes.strip():
        parts.append(storyboard.global_style.continuity_notes.strip())
    selected_characters = storyboard.characters if characters is None else characters
    for char in selected_characters:
        char_line = f"{char.name.strip()}: {char.description.strip()}".strip()
        if char_line:
            parts.append(char_line)
    return ", ".join(part for part in parts if part)


def validate_png_file(path: Path, expected_width: int, expected_height: int) -> None:
    """Validate PNG signature and IHDR dimensions without external imaging libraries."""
    if not path.exists() or not path.is_file():
        raise PermanentTaskError(f"Generated image file is missing: {path}")
    data = path.read_bytes()
    if len(data) < 24 or not data.startswith(PNG_SIGNATURE) or data[12:16] != b"IHDR":
        raise PermanentTaskError(f"Generated image is not a valid PNG file: {path}")
    actual_width, actual_height = struct.unpack(">II", data[16:24])
    if actual_width != expected_width or actual_height != expected_height:
        raise PermanentTaskError(
            f"Generated image dimensions {actual_width}x{actual_height} "
            f"do not match expected {expected_width}x{expected_height}"
        )


class PrepareReferenceSheetTaskHandler:
    """Workflow task handler for generating style and character reference sheets."""

    def __init__(
        self,
        image_generator: ImageGeneratorPort,
        defaults: ImageGenerationDefaults,
        asset_root: Path | None = None,
    ) -> None:
        self.image_generator = image_generator
        self.defaults = defaults
        self.asset_root = (asset_root or Path.cwd()).resolve()

    def __call__(self, context: WorkflowTaskContext) -> WorkflowTaskOutput:
        char_id = parse_character_id_from_task_id(context.task.task_id)
        if char_id is not None:
            return self._run_character_reference(context, char_id)
        return self._run_style_reference(context)

    def _run_style_reference(self, context: WorkflowTaskContext) -> WorkflowTaskOutput:
        prompt = build_style_reference_prompt(context.storyboard)
        metadata_path = context.staging_dir / "style_reference_sheet.metadata.json"
        if not prompt:
            payload: dict[str, Any] = {
                "reference_id": STYLE_REFERENCE_ID,
                "reference_kind": "style",
                "status": "insufficient_information",
                "fingerprint": context.fingerprint,
                "limitations": ["insufficient_style_reference_information"],
                "ai_generated_disclosure": AI_DISCLOSURE_TEXT,
            }
            metadata_path.write_text(
                json.dumps(payload, indent=2, sort_keys=True),
                encoding="utf-8",
            )
            return WorkflowTaskOutput(
                output_paths=(metadata_path,),
                metadata=payload,
                input_summary={"reference_id": STYLE_REFERENCE_ID, "status": "insufficient"},
            )

        image_path = context.staging_dir / "style_reference_sheet.png"
        result = self.image_generator.generate_image(
            ImageGenerationRequest(
                shot_id="ref_style_global",
                prompt=prompt,
                negative_prompt=self.defaults.default_negative_prompt,
                visual_style=context.storyboard.global_style.visual_style,
                continuity_notes=context.storyboard.global_style.continuity_notes,
                width=self.defaults.width,
                height=self.defaults.height,
                seed=self.defaults.default_seed,
                num_inference_steps=self.defaults.num_inference_steps,
                guidance_scale=self.defaults.guidance_scale,
                draft_mode=context.storyboard.generation.draft_mode,
                output_path=image_path,
            )
        )
        validate_png_file(
            result.image_path,
            expected_width=self.defaults.width,
            expected_height=self.defaults.height,
        )
        payload = {
            "reference_id": STYLE_REFERENCE_ID,
            "reference_kind": "style",
            "status": "generated",
            "visual_style": context.storyboard.global_style.visual_style,
            "continuity_notes": context.storyboard.global_style.continuity_notes,
            "prompt": prompt,
            "fingerprint": context.fingerprint,
            "provider": result.provider,
            "model": result.model,
            "revision": result.revision,
            "device": result.device,
            "width": result.width,
            "height": result.height,
            "seed": result.seed,
            "parameters": result.parameters,
            "latency_ms": result.latency_ms,
            "cost_basis": result.cost_basis,
            "limitations": list(result.limitations),
            "ai_generated_disclosure": AI_DISCLOSURE_TEXT,
        }
        metadata_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        return WorkflowTaskOutput(
            output_paths=(result.image_path, metadata_path),
            metadata=payload,
            input_summary={"reference_id": STYLE_REFERENCE_ID, "provider": result.provider},
        )

    def _run_character_reference(
        self,
        context: WorkflowTaskContext,
        character_id: str,
    ) -> WorkflowTaskOutput:
        char = next(
            (item for item in context.storyboard.characters if item.character_id == character_id),
            None,
        )
        if char is None:
            raise PermanentTaskError(f"Character '{character_id}' not found in storyboard")

        ref_id = f"character:{char.character_id}"
        metadata_path = (
            context.staging_dir / f"character_{char.character_id}_reference_sheet.metadata.json"
        )
        prompt = build_character_reference_prompt(char)
        if not prompt:
            payload: dict[str, Any] = {
                "reference_id": ref_id,
                "reference_kind": "character",
                "character_id": char.character_id,
                "status": "insufficient_information",
                "fingerprint": context.fingerprint,
                "limitations": ["insufficient_character_reference_information"],
                "ai_generated_disclosure": AI_DISCLOSURE_TEXT,
            }
            metadata_path.write_text(
                json.dumps(payload, indent=2, sort_keys=True),
                encoding="utf-8",
            )
            return WorkflowTaskOutput(
                output_paths=(metadata_path,),
                metadata=payload,
                input_summary={"reference_id": ref_id, "status": "insufficient"},
            )

        reference_assets: tuple[Path, ...] = ()
        if char.reference_asset:
            resolved_asset = self._resolve_asset_path(char.reference_asset)
            if not resolved_asset.exists() or not resolved_asset.is_file():
                raise PermanentTaskError(
                    f"Character '{char.character_id}' reference_asset not found: {resolved_asset}"
                )
            reference_assets = (resolved_asset,)

        image_path = context.staging_dir / f"character_{char.character_id}_reference_sheet.png"
        result = self.image_generator.generate_image(
            ImageGenerationRequest(
                shot_id=f"ref_char_{char.character_id}",
                prompt=prompt,
                negative_prompt=self.defaults.default_negative_prompt,
                character_context=(f"{char.name}: {char.description}",),
                reference_assets=reference_assets,
                width=self.defaults.width,
                height=self.defaults.height,
                seed=self.defaults.default_seed,
                num_inference_steps=self.defaults.num_inference_steps,
                guidance_scale=self.defaults.guidance_scale,
                draft_mode=context.storyboard.generation.draft_mode,
                output_path=image_path,
            )
        )
        validate_png_file(
            result.image_path,
            expected_width=self.defaults.width,
            expected_height=self.defaults.height,
        )
        payload = {
            "reference_id": ref_id,
            "reference_kind": "character",
            "character_id": char.character_id,
            "character_name": char.name,
            "character_description": char.description,
            "user_reference_asset": char.reference_asset,
            "status": "generated",
            "prompt": prompt,
            "fingerprint": context.fingerprint,
            "provider": result.provider,
            "model": result.model,
            "revision": result.revision,
            "device": result.device,
            "width": result.width,
            "height": result.height,
            "seed": result.seed,
            "parameters": result.parameters,
            "latency_ms": result.latency_ms,
            "cost_basis": result.cost_basis,
            "conditioning_applied": result.conditioning_applied,
            "conditioning_mode": result.conditioning_mode,
            "limitations": list(result.limitations),
            "ai_generated_disclosure": AI_DISCLOSURE_TEXT,
        }
        metadata_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        return WorkflowTaskOutput(
            output_paths=(result.image_path, metadata_path),
            metadata=payload,
            input_summary={"reference_id": ref_id, "provider": result.provider},
        )

    def _resolve_asset_path(self, raw: str) -> Path:
        path = Path(raw)
        return path if path.is_absolute() else (self.asset_root / path).resolve()


class GenerateKeyframeTaskHandler:
    """Workflow task handler for per-shot still-image keyframe generation."""

    def __init__(
        self,
        image_generator: ImageGeneratorPort,
        defaults: ImageGenerationDefaults,
        asset_root: Path | None = None,
    ) -> None:
        self.image_generator = image_generator
        self.defaults = defaults
        self.asset_root = (asset_root or Path.cwd()).resolve()

    def __call__(self, context: WorkflowTaskContext) -> WorkflowTaskOutput:
        shot_id = context.task.shot_id
        if shot_id is None:
            raise PermanentTaskError("generate_keyframe task requires a shot_id")
        shot = next((s for s in context.storyboard.shots if s.shot_id == shot_id), None)
        if shot is None:
            raise PermanentTaskError(f"Shot '{shot_id}' not found in storyboard")

        overrides = self._shot_overrides(shot)
        width = int(overrides.get("width", self.defaults.width))
        height = int(overrides.get("height", self.defaults.height))
        steps = int(overrides.get("num_inference_steps", self.defaults.num_inference_steps))
        guidance = float(overrides.get("guidance_scale", self.defaults.guidance_scale))
        seed_raw = overrides.get("seed", self.defaults.default_seed)
        seed = int(seed_raw) if seed_raw is not None else None
        negative_prompt = (
            shot.negative_prompt
            if shot.negative_prompt is not None
            else overrides.get("negative_prompt", self.defaults.default_negative_prompt)
        )

        resolved_chars = resolve_shot_characters(context.storyboard, shot)
        composed_prompt = build_keyframe_prompt(
            context.storyboard,
            shot,
            characters=resolved_chars,
        )

        image_path = context.staging_dir / f"{shot.shot_id}_keyframe.png"
        metadata_path = context.staging_dir / f"{shot.shot_id}_keyframe.metadata.json"

        style_reference_image = self._first_png(
            context.upstream_artifacts.get(STYLE_REFERENCE_TASK_ID, ())
        )
        character_entries: list[tuple[str, Path]] = []
        for char in resolved_chars:
            png = self._first_png(
                context.upstream_artifacts.get(
                    character_reference_task_id(char.character_id), ()
                )
            )
            if png is not None:
                character_entries.append((char.character_id, png))
        character_reference_images = tuple(path for _, path in character_entries)
        reference_assets = tuple(
            self._resolve_asset_path(char.reference_asset)
            for char in resolved_chars
            if char.reference_asset
        )
        character_context = tuple(f"{char.name}: {char.description}" for char in resolved_chars)

        selected_reference_id: str | None = None
        selected_reference_type: str | None = None
        selected_reference_path: Path | None = None
        if character_entries:
            primary_char_id, primary_char_path = character_entries[0]
            selected_reference_id = f"character:{primary_char_id}"
            selected_reference_type = "character"
            selected_reference_path = primary_char_path
        elif style_reference_image is not None:
            selected_reference_id = STYLE_REFERENCE_ID
            selected_reference_type = "style"
            selected_reference_path = style_reference_image

        selected_reference_sha256 = (
            hashlib.sha256(selected_reference_path.read_bytes()).hexdigest()
            if selected_reference_path is not None and selected_reference_path.exists()
            else None
        )

        neg_prompt_str = str(negative_prompt) if negative_prompt is not None else None
        result = self.image_generator.generate_image(
            ImageGenerationRequest(
                shot_id=shot.shot_id,
                prompt=composed_prompt,
                negative_prompt=neg_prompt_str,
                visual_style=context.storyboard.global_style.visual_style,
                continuity_notes=context.storyboard.global_style.continuity_notes,
                character_context=character_context,
                reference_assets=reference_assets,
                style_reference_image=style_reference_image,
                character_reference_images=character_reference_images,
                conditioning_mode=self.defaults.conditioning_mode,
                reference_style_fidelity=self.defaults.reference_style_fidelity,
                conditioning_fallback=self.defaults.conditioning_fallback,
                width=width,
                height=height,
                seed=seed,
                num_inference_steps=steps,
                guidance_scale=guidance,
                draft_mode=context.storyboard.generation.draft_mode,
                output_path=image_path,
            )
        )

        validate_png_file(result.image_path, expected_width=width, expected_height=height)

        limitations = list(result.limitations)
        if (
            len(character_entries) > 1
            and "multi_character_conditioning_unsupported_using_primary_character"
            not in limitations
        ):
            limitations.append("multi_character_conditioning_unsupported_using_primary_character")

        metadata_payload = {
            "shot_id": shot.shot_id,
            "fingerprint": context.fingerprint,
            "provider": result.provider,
            "model": result.model,
            "revision": result.revision,
            "device": result.device,
            "width": result.width,
            "height": result.height,
            "seed": result.seed,
            "prompt": composed_prompt,
            "negative_prompt": neg_prompt_str,
            "parameters": result.parameters,
            "latency_ms": result.latency_ms,
            "cost_basis": result.cost_basis,
            "resolved_characters": [char.character_id for char in resolved_chars],
            "style_reference_image": (
                str(style_reference_image) if style_reference_image is not None else None
            ),
            "character_reference_images": [str(p) for p in character_reference_images],
            "selected_reference_id": selected_reference_id,
            "selected_reference_type": selected_reference_type,
            "selected_reference_path": (
                str(selected_reference_path) if selected_reference_path is not None else None
            ),
            "selected_reference_sha256": selected_reference_sha256,
            "reference_style_fidelity": self.defaults.reference_style_fidelity,
            "conditioning_fallback": self.defaults.conditioning_fallback,
            "conditioning_requested": result.conditioning_requested,
            "requested_conditioning_mode": result.requested_conditioning_mode,
            "conditioning_applied": result.conditioning_applied,
            "conditioning_mode": result.conditioning_mode,
            "fallback_reason": result.fallback_reason,
            "limitations": limitations,
            "ai_generated_disclosure": AI_DISCLOSURE_TEXT,
        }
        metadata_path.write_text(
            json.dumps(metadata_payload, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        return WorkflowTaskOutput(
            output_paths=(result.image_path, metadata_path),
            metadata=metadata_payload,
            input_summary={"shot_id": shot.shot_id, "provider": result.provider},
        )

    @staticmethod
    def _first_png(paths: Sequence[Path]) -> Path | None:
        return next((p for p in paths if p.suffix.lower() == ".png" and p.exists()), None)

    @staticmethod
    def _shot_overrides(shot: Shot) -> dict[str, Any]:
        raw = shot.overrides.get("generate_keyframe")
        return raw if isinstance(raw, dict) else {}

    def _resolve_asset_path(self, raw: str) -> Path:
        path = Path(raw)
        return path if path.is_absolute() else (self.asset_root / path).resolve()


@dataclass(frozen=True)
class KeyframeRunOutput:
    run_id: str
    status: str
    resumed: bool
    succeeded_count: int
    cached_count: int
    failed_count: int
    excluded_count: int
    generated_images: dict[str, str]
    generated_references: dict[str, str] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()

    def to_display_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "status": self.status,
            "resumed": self.resumed,
            "succeeded_count": self.succeeded_count,
            "cached_count": self.cached_count,
            "failed_count": self.failed_count,
            "excluded_count": self.excluded_count,
            "generated_images": self.generated_images,
            "generated_references": self.generated_references,
            "warnings": list(self.warnings),
        }


class GenerateKeyframesUseCase:
    """Executes reference-sheet and keyframe generation sequentially via the workflow engine."""

    def __init__(
        self,
        workflow_engine: WorkflowEnginePort,
        image_generator: ImageGeneratorPort,
        defaults: ImageGenerationDefaults,
        asset_root: Path | None = None,
    ) -> None:
        self.workflow_engine = workflow_engine
        self.image_generator = image_generator
        self.defaults = defaults
        self.asset_root = (asset_root or Path.cwd()).resolve()

    def run(
        self,
        storyboard: Storyboard,
        *,
        target_stages: Sequence[str] | None = None,
        target_shots: Sequence[str] | None = None,
        force: bool = False,
        force_task_ids: Sequence[str] = (),
        resume_run_id: str | None = None,
    ) -> KeyframeRunOutput:
        reference_handler = PrepareReferenceSheetTaskHandler(
            image_generator=self.image_generator,
            defaults=self.defaults,
            asset_root=self.asset_root,
        )
        keyframe_handler = GenerateKeyframeTaskHandler(
            image_generator=self.image_generator,
            defaults=self.defaults,
            asset_root=self.asset_root,
        )
        handlers: dict[str, WorkflowTaskHandler] = {
            "validate_storyboard": self._validate_handler,
            "prepare_reference_sheet": reference_handler,
            "generate_keyframe": keyframe_handler,
        }
        effective_stages = (
            tuple(target_stages) if target_stages is not None else ("generate_keyframe",)
        )
        return self._run_with_workflow_engine(
            storyboard,
            handlers,
            effective_stages,
            target_shots,
            force,
            force_task_ids,
            resume_run_id,
        )

    def _validate_handler(self, context: WorkflowTaskContext) -> WorkflowTaskOutput:
        return self._validate_handler_static(context)

    @staticmethod
    def _validate_handler_static(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        report = context.staging_dir / "storyboard_validated.json"
        report.write_text(
            json.dumps(
                {
                    "schema_version": context.storyboard.schema_version,
                    "shot_count": len(context.storyboard.shots),
                },
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        return WorkflowTaskOutput(output_paths=(report,))

    def _run_with_workflow_engine(
        self,
        storyboard: Storyboard,
        handlers: dict[str, WorkflowTaskHandler],
        effective_stages: Sequence[str],
        target_shots: Sequence[str] | None,
        force: bool,
        force_task_ids: Sequence[str],
        resume_run_id: str | None,
    ) -> KeyframeRunOutput:
        try:
            result: WorkflowExecutionResult = self.workflow_engine.execute(
                WorkflowExecutionRequest(
                    storyboard=storyboard,
                    task_handlers=handlers,
                    max_concurrency=1,
                    target_stages=effective_stages,
                    target_shots=target_shots,
                    force=force,
                    force_task_ids=force_task_ids,
                    resume_run_id=resume_run_id,
                )
            )
        finally:
            self.image_generator.release()

        generated_images: dict[str, str] = {}
        generated_references: dict[str, str] = {}
        for rec in result.task_results:
            if rec.stage == "generate_keyframe" and rec.shot_id is not None and rec.output_paths:
                png_path = next((p for p in rec.output_paths if p.suffix == ".png"), None)
                if png_path is not None:
                    generated_images[rec.shot_id] = str(png_path)
            elif rec.stage == "prepare_reference_sheet" and rec.output_paths:
                png_path = next((p for p in rec.output_paths if p.suffix == ".png"), None)
                if png_path is not None:
                    char_id = parse_character_id_from_task_id(rec.task_id)
                    ref_key = f"character:{char_id}" if char_id is not None else STYLE_REFERENCE_ID
                    generated_references[ref_key] = str(png_path)

        return KeyframeRunOutput(
            run_id=result.run_id,
            status=result.status,
            resumed=result.resumed,
            succeeded_count=result.succeeded_count,
            cached_count=result.cached_count,
            failed_count=result.failed_count,
            excluded_count=result.excluded_count,
            generated_images=generated_images,
            generated_references=generated_references,
            warnings=result.warnings,
        )

class GenerateMotionVideoTaskHandler:
    """Workflow task handler for per-shot deterministic Ken Burns motion video generation.

    Calls :class:`VideoGeneratorPort` to produce an MP4 clip from the upstream
    keyframe image. This is deterministic animation, not AI image-to-video generation.
    """

    def __init__(
        self,
        video_generator: VideoGeneratorPort,
        defaults: ImageGenerationDefaults,
        asset_root: Path | None = None,
        video_validator: Callable[[Path], ValidatedVideoMetadata] | None = None,
    ) -> None:
        self.video_generator = video_generator
        self.defaults = defaults
        self.asset_root = (asset_root or Path.cwd()).resolve()
        self.video_validator = video_validator

    def __call__(self, context: WorkflowTaskContext) -> WorkflowTaskOutput:
        shot_id = context.task.shot_id
        if shot_id is None:
            raise PermanentTaskError("generate_motion_video task requires a shot_id")
        shot = next((s for s in context.storyboard.shots if s.shot_id == shot_id), None)
        if shot is None:
            raise PermanentTaskError(f"Shot '{shot_id}' not found in storyboard")

        keyframe_task_id = f"shot.{shot.shot_id}.generate_keyframe"
        keyframe_image = self._first_png(
            context.upstream_artifacts.get(keyframe_task_id, ())
        )
        if keyframe_image is None:
            raise PermanentTaskError(
                f"Keyframe image not found for shot '{shot_id}'; "
                "run generate_keyframe first."
            )

        overrides = self._shot_overrides(shot)
        width = int(overrides.get("width", self.defaults.width))
        height = int(overrides.get("height", self.defaults.height))
        fps = float(overrides.get("fps", 30.0))
        duration_sec = float(overrides.get("duration_sec", shot.intended_duration_sec))
        steps = int(overrides.get("num_inference_steps", self.defaults.num_inference_steps))
        guidance = float(overrides.get("guidance_scale", self.defaults.guidance_scale))
        seed_raw = overrides.get("seed", self.defaults.default_seed)
        seed = int(seed_raw) if seed_raw is not None else None

        request = VideoGenerationRequest(
            shot_id=shot.shot_id,
            prompt=shot.image_prompt or shot.visual_description,
            output_path=context.staging_dir / f"{shot.shot_id}_keyframe_video.mp4",
            negative_prompt=shot.negative_prompt,
            visual_style=context.storyboard.global_style.visual_style,
            continuity_notes=context.storyboard.global_style.continuity_notes,
            character_context=(),
            reference_assets=(),
            keyframe_image=keyframe_image,
            motion_prompt=shot.motion_prompt,
            duration_sec=duration_sec,
            fps=fps,
            width=width,
            height=height,
            seed=seed,
            num_inference_steps=steps,
            guidance_scale=guidance,
            draft_mode=context.storyboard.generation.draft_mode,
        )

        result: VideoGenerationResult = self.video_generator.generate_video(request)

        if (
            not result.video_path.exists()
            or not result.video_path.is_file()
            or result.video_path.stat().st_size == 0
        ):
            raise PermanentTaskError(
                f"Video generation produced no valid output for shot '{shot.shot_id}'."
            )

        validated_video: ValidatedVideoMetadata | None = None
        if self.video_validator is not None:
            try:
                validated_video = self.video_validator(result.video_path)
            except ValueError as exc:
                raise PermanentTaskError(
                    f"Video generation produced an invalid output for shot '{shot.shot_id}': {exc}"
                ) from exc

        metadata_payload: dict[str, Any] = {
            "shot_id": shot.shot_id,
            "fingerprint": context.fingerprint,
            "provider": result.provider,
            "model": result.model,
            "revision": result.revision,
            "device": result.device,
            "width": result.width,
            "height": result.height,
            "seed": result.seed,
            "prompt": request.prompt,
            "negative_prompt": request.negative_prompt,
            "keyframe_image": str(keyframe_image),
            "parameters": result.parameters,
            "latency_ms": result.latency_ms,
            "cost_basis": result.cost_basis,
            "limitations": list(result.limitations),
            "fps": result.fps,
            "duration_sec": result.duration_sec,
            "motion_prompt": request.motion_prompt,
            "ai_generated_disclosure": AI_DISCLOSURE_TEXT,
        }
        if validated_video is not None:
            metadata_payload["validated_video"] = {
                "width": validated_video.width,
                "height": validated_video.height,
                "duration_sec": validated_video.duration_sec,
                "fps": validated_video.fps,
                "codec": validated_video.codec,
            }

        metadata_path = context.staging_dir / f"{shot.shot_id}_keyframe_video.metadata.json"
        metadata_path.write_text(
            json.dumps(metadata_payload, indent=2, sort_keys=True),
            encoding="utf-8",
        )

        return WorkflowTaskOutput(
            output_paths=(result.video_path, metadata_path),
            metadata=metadata_payload,
            input_summary={"shot_id": shot.shot_id, "provider": result.provider},
        )

    @staticmethod
    def _first_png(paths: Sequence[Path]) -> Path | None:
        return next((p for p in paths if p.suffix.lower() == ".png" and p.exists()), None)

    @staticmethod
    def _shot_overrides(shot: Shot) -> dict[str, Any]:
        raw = shot.overrides.get("generate_motion_video")
        return raw if isinstance(raw, dict) else {}


@dataclass(frozen=True)
class VideoRunOutput:
    run_id: str
    status: str
    resumed: bool
    succeeded_count: int
    cached_count: int
    failed_count: int
    excluded_count: int
    generated_videos: dict[str, str]
    generated_images: dict[str, str]
    generated_references: dict[str, str] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()

    def to_display_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "status": self.status,
            "resumed": self.resumed,
            "succeeded_count": self.succeeded_count,
            "cached_count": self.cached_count,
            "failed_count": self.failed_count,
            "excluded_count": self.excluded_count,
            "generated_videos": self.generated_videos,
            "generated_images": self.generated_images,
            "generated_references": self.generated_references,
            "warnings": list(self.warnings),
        }


class GenerateVideosUseCase:
    """Executes reference-sheet, keyframe, and motion-video stages via the workflow engine."""

    def __init__(
        self,
        workflow_engine: WorkflowEnginePort,
        image_generator: ImageGeneratorPort,
        video_generator: VideoGeneratorPort,
        defaults: ImageGenerationDefaults,
        asset_root: Path | None = None,
        video_validator: Callable[[Path], ValidatedVideoMetadata] | None = None,
    ) -> None:
        self.workflow_engine = workflow_engine
        self.image_generator = image_generator
        self.video_generator = video_generator
        self.defaults = defaults
        self.asset_root = (asset_root or Path.cwd()).resolve()
        self.video_validator = video_validator

    def run(
        self,
        storyboard: Storyboard,
        *,
        target_stages: Sequence[str] | None = None,
        target_shots: Sequence[str] | None = None,
        force: bool = False,
        force_task_ids: Sequence[str] = (),
        resume_run_id: str | None = None,
    ) -> VideoRunOutput:
        reference_handler = PrepareReferenceSheetTaskHandler(
            image_generator=self.image_generator,
            defaults=self.defaults,
            asset_root=self.asset_root,
        )
        keyframe_handler = GenerateKeyframeTaskHandler(
            image_generator=self.image_generator,
            defaults=self.defaults,
            asset_root=self.asset_root,
        )
        video_handler = GenerateMotionVideoTaskHandler(
            video_generator=self.video_generator,
            defaults=self.defaults,
            asset_root=self.asset_root,
            video_validator=self.video_validator,
        )
        handlers: dict[str, WorkflowTaskHandler] = {
            "validate_storyboard": GenerateKeyframesUseCase._validate_handler_static,
            "prepare_reference_sheet": reference_handler,
            "generate_keyframe": keyframe_handler,
            "generate_motion_video": video_handler,
        }
        effective_stages = (
            tuple(target_stages) if target_stages is not None else ("generate_motion_video",)
        )
        try:
            result: WorkflowExecutionResult = self.workflow_engine.execute(
                WorkflowExecutionRequest(
                    storyboard=storyboard,
                    task_handlers=handlers,
                    max_concurrency=1,
                    target_stages=effective_stages,
                    target_shots=target_shots,
                    force=force,
                    force_task_ids=force_task_ids,
                    resume_run_id=resume_run_id,
                )
            )
        finally:
            self.image_generator.release()
            self.video_generator.release()

        generated_videos: dict[str, str] = {}
        generated_images: dict[str, str] = {}
        generated_references: dict[str, str] = {}
        for rec in result.task_results:
            if (
                rec.stage == "generate_motion_video"
                and rec.shot_id is not None
                and rec.output_paths
            ):
                mp4_path = next((p for p in rec.output_paths if p.suffix == ".mp4"), None)
                if mp4_path is not None:
                    generated_videos[rec.shot_id] = str(mp4_path)
            elif rec.stage == "generate_keyframe" and rec.shot_id is not None and rec.output_paths:
                png_path = next((p for p in rec.output_paths if p.suffix == ".png"), None)
                if png_path is not None:
                    generated_images[rec.shot_id] = str(png_path)
            elif rec.stage == "prepare_reference_sheet" and rec.output_paths:
                png_path = next((p for p in rec.output_paths if p.suffix == ".png"), None)
                if png_path is not None:
                    char_id = parse_character_id_from_task_id(rec.task_id)
                    ref_key = f"character:{char_id}" if char_id is not None else STYLE_REFERENCE_ID
                    generated_references[ref_key] = str(png_path)

        return VideoRunOutput(
            run_id=result.run_id,
            status=result.status,
            resumed=result.resumed,
            succeeded_count=result.succeeded_count,
            cached_count=result.cached_count,
            failed_count=result.failed_count,
            excluded_count=result.excluded_count,
            generated_videos=generated_videos,
            generated_images=generated_images,
            generated_references=generated_references,
            warnings=result.warnings,
        )
