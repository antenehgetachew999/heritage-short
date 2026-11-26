from __future__ import annotations

import hashlib
import json
import platform
import time
import wave
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from heritage_short.application.generate_keyframes import (
    GenerateKeyframesUseCase,
    GenerateKeyframeTaskHandler,
    GenerateMotionVideoTaskHandler,
    ImageGenerationDefaults,
    PrepareReferenceSheetTaskHandler,
)
from heritage_short.application.generate_music import (
    GenerateMusicCandidatesTaskHandler,
    MusicGenerationDefaults,
    SelectMusicCandidateTaskHandler,
)
from heritage_short.application.ports.music_selection import MusicSelectionStorePort
from heritage_short.application.ports.workflow_engine import (
    PermanentTaskError,
    WorkflowEnginePort,
    WorkflowExecutionRequest,
    WorkflowExecutionResult,
    WorkflowTaskContext,
    WorkflowTaskHandler,
    WorkflowTaskOutput,
)
from heritage_short.domain.models import OutputFormat, Storyboard
from heritage_short.domain.subtitles import SubtitlePolicyConfig, lint_srt_file
from heritage_short.ports.final_exporter import (
    FinalExporterPort,
    FinalExportFormatSpec,
    FinalExportRequest,
    FinalExportResult,
)
from heritage_short.ports.image_generator import ImageGeneratorPort
from heritage_short.ports.music_generator import MusicGeneratorPort
from heritage_short.ports.speech_generator import SpeechGeneratorPort, SpeechRequest
from heritage_short.ports.subtitle_writer import SubtitleCue, SubtitleWriterPort
from heritage_short.ports.video_generator import ValidatedVideoMetadata, VideoGeneratorPort


@dataclass(frozen=True)
class FinalExportDefaults:
    audio_target_lufs: float = -14.0
    audio_max_true_peak_dbtp: float = -1.0
    audio_loudness_tolerance_lu: float = 2.0
    framing_mode: str = "crop"
    end_card_duration_sec: float = 3.0
    subtitle_policy: SubtitlePolicyConfig = field(default_factory=SubtitlePolicyConfig)


@dataclass(frozen=True)
class ExportFinalOutput:
    run_id: str
    status: str
    resumed: bool
    succeeded_count: int
    cached_count: int
    failed_count: int
    excluded_count: int
    exports: dict[str, str]
    release_manifest_path: str | None
    mastered_audio_path: str | None
    loudness: dict[str, Any] = field(default_factory=dict)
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
            "exports": self.exports,
            "release_manifest_path": self.release_manifest_path,
            "mastered_audio_path": self.mastered_audio_path,
            "loudness": self.loudness,
            "warnings": list(self.warnings),
        }


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_resolution(fmt: OutputFormat) -> tuple[int, int]:
    raw = fmt.resolution.lower().strip()
    if "x" in raw:
        w_s, h_s = raw.split("x", 1)
        try:
            w, h = int(w_s), int(h_s)
            if w >= 16 and h >= 16:
                return w, h
        except ValueError:
            pass
    return (1080, 1920) if fmt.aspect_ratio == "9:16" else (1920, 1080)


def _wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as wf:
        rate = wf.getframerate()
        frames = wf.getnframes()
        return frames / float(rate) if rate > 0 else 0.0


def _pad_wav_to_duration(
    source_path: Path,
    *,
    target_duration_sec: float,
    output_path: Path,
) -> Path:
    with wave.open(str(source_path), "rb") as wf:
        nchannels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        nframes = wf.getnframes()
        target_frames = max(nframes, round(target_duration_sec * framerate))
        if target_frames <= nframes:
            return source_path
        frames = wf.readframes(nframes)

    pad_bytes = b"\x00" * ((target_frames - nframes) * nchannels * sampwidth)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output_path), "wb") as out_wf:
        out_wf.setnchannels(nchannels)
        out_wf.setsampwidth(sampwidth)
        out_wf.setframerate(framerate)
        out_wf.writeframes(frames + pad_bytes)
    return output_path


class GenerateNarrationTaskHandler:
    def __init__(self, speech_generator: SpeechGeneratorPort) -> None:
        self.speech_generator = speech_generator

    def __call__(self, context: WorkflowTaskContext) -> WorkflowTaskOutput:
        shot_id = context.task.shot_id
        if shot_id is None:
            raise PermanentTaskError("generate_narration task requires a shot_id")
        shot = next((s for s in context.storyboard.shots if s.shot_id == shot_id), None)
        if shot is None:
            raise PermanentTaskError(f"Shot '{shot_id}' not found in storyboard")

        language = context.storyboard.narration.language
        describe = getattr(self.speech_generator, "model_for_language", None)
        try:
            tts_model = describe(language) if callable(describe) else None
        except Exception:
            tts_model = None
        started = time.perf_counter()
        segments = self.speech_generator.synthesize_batch(
            requests=[
                SpeechRequest(
                    shot_id=shot.shot_id,
                    text=shot.narration_text,
                    language=context.storyboard.narration.language,
                    voice=context.storyboard.narration.voice,
                    style_instructions=context.storyboard.narration.style_instructions,
                )
            ],
            output_dir=context.staging_dir,
        )
        seg = segments[0]
        meta_path = context.staging_dir / f"{shot.shot_id}_narration.json"
        latency_ms = round((time.perf_counter() - started) * 1000, 1)
        meta_payload = {
            "shot_id": shot.shot_id,
            "audio_path": str(seg.audio_path),
            "duration_sec": seg.duration_sec,
            "provider": type(self.speech_generator).__name__,
            "model": tts_model or type(self.speech_generator).__name__,
            "parameters": {
                "language": language,
                "voice": context.storyboard.narration.voice,
                "style_instructions": context.storyboard.narration.style_instructions,
                "text_chars": len(shot.narration_text),
            },
            "seed": None,
            "latency_ms": latency_ms,
            "cost_usd": 0.0,
        }
        meta_path.write_text(json.dumps(meta_payload, indent=2, sort_keys=True), encoding="utf-8")
        return WorkflowTaskOutput(
            output_paths=(seg.audio_path, meta_path),
            metadata=meta_payload,
            input_summary={"shot_id": shot.shot_id, "duration_sec": seg.duration_sec},
        )


class BuildSubtitleTimingTaskHandler:
    def __call__(self, context: WorkflowTaskContext) -> WorkflowTaskOutput:
        shot_id = context.task.shot_id
        if shot_id is None:
            raise PermanentTaskError("build_subtitle_timing task requires a shot_id")
        shot = next((s for s in context.storyboard.shots if s.shot_id == shot_id), None)
        if shot is None:
            raise PermanentTaskError(f"Shot '{shot_id}' not found in storyboard")

        narr_task_id = f"shot.{shot.shot_id}.generate_narration"
        narr_paths = context.upstream_artifacts.get(narr_task_id, ())
        wav_path = next(
            (p for p in narr_paths if p.suffix.lower() == ".wav" and p.exists()), None
        )
        meta_path = next(
            (p for p in narr_paths if p.suffix.lower() == ".json" and p.exists()), None
        )
        duration_sec = shot.intended_duration_sec
        if meta_path is not None:
            duration_sec = float(
                json.loads(meta_path.read_text(encoding="utf-8")).get("duration_sec", duration_sec)
            )
        elif wav_path is not None:
            duration_sec = _wav_duration(wav_path)

        subtitle_text = next(
            (
                line.text
                for line in context.storyboard.subtitles.english_subtitles
                if line.shot_id == shot.shot_id
            ),
            shot.narration_text,
        )
        out_path = context.staging_dir / f"{shot.shot_id}_subtitle.json"
        payload = {
            "shot_id": shot.shot_id,
            "text": subtitle_text,
            "duration_sec": duration_sec,
            "narration_wav": str(wav_path) if wav_path is not None else None,
        }
        out_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        return WorkflowTaskOutput(
            output_paths=(out_path,),
            metadata=payload,
            input_summary={"shot_id": shot.shot_id, "duration_sec": duration_sec},
        )


class AssembleFinalTaskHandler:
    """Workflow task handler for Phase 3 mastering, dual-aspect exports, and release manifest."""

    def __init__(
        self,
        final_exporter: FinalExporterPort,
        subtitle_writer: SubtitleWriterPort,
        defaults: FinalExportDefaults | None = None,
        music_defaults: MusicGenerationDefaults | None = None,
    ) -> None:
        self.final_exporter = final_exporter
        self.subtitle_writer = subtitle_writer
        self.defaults = defaults or FinalExportDefaults()
        self.music_defaults = music_defaults or MusicGenerationDefaults()

    def __call__(self, context: WorkflowTaskContext) -> WorkflowTaskOutput:
        storyboard = context.storyboard
        ordered_shots = sorted(storyboard.shots, key=lambda s: s.sequence)

        narration_segments: list[Path] = []
        cues: list[SubtitleCue] = []
        cursor = 0.0
        shot_videos: list[tuple[Path | None, Path | None, float]] = []
        input_artifacts: list[dict[str, Any]] = []

        for shot in ordered_shots:
            sub_task_id = f"shot.{shot.shot_id}.build_subtitle_timing"
            sub_paths = context.upstream_artifacts.get(sub_task_id, ())
            sub_json = next(
                (p for p in sub_paths if p.suffix.lower() == ".json" and p.exists()), None
            )
            if sub_json is None:
                raise PermanentTaskError(
                    f"Missing subtitle timing artifact for shot '{shot.shot_id}'."
                )
            sub_data = json.loads(sub_json.read_text(encoding="utf-8"))
            wav_raw = sub_data.get("narration_wav")
            wav_path = Path(wav_raw) if isinstance(wav_raw, str) else None
            if wav_path is None or not wav_path.exists():
                raise PermanentTaskError(f"Missing narration WAV for shot '{shot.shot_id}'.")
            seg_dur = float(sub_data["duration_sec"])
            slot_dur = max(seg_dur, shot.intended_duration_sec)
            aligned_wav = _pad_wav_to_duration(
                wav_path,
                target_duration_sec=slot_dur,
                output_path=context.staging_dir / "narration" / f"{shot.shot_id}_aligned.wav",
            )
            narration_segments.append(aligned_wav)
            cues.append(
                SubtitleCue(
                    index=len(cues) + 1,
                    start_sec=cursor,
                    end_sec=cursor + seg_dur,
                    text=str(sub_data["text"]),
                )
            )
            cursor += slot_dur
            input_artifacts.append(
                {
                    "kind": "narration_segment",
                    "shot_id": shot.shot_id,
                    "filename": wav_path.name,
                    "sha256": _sha256_file(wav_path),
                }
            )

            vid_task_id = f"shot.{shot.shot_id}.generate_motion_video"
            vid_paths = context.upstream_artifacts.get(vid_task_id, ())
            mp4_path = next(
                (p for p in vid_paths if p.suffix.lower() == ".mp4" and p.exists()), None
            )
            shot_videos.append((mp4_path, None, slot_dur))
            if mp4_path is not None:
                input_artifacts.append(
                    {
                        "kind": "motion_video",
                        "shot_id": shot.shot_id,
                        "filename": mp4_path.name,
                        "sha256": _sha256_file(mp4_path),
                    }
                )

        subtitles_path = context.staging_dir / "subtitles" / "english.srt"
        subtitles_path.parent.mkdir(parents=True, exist_ok=True)
        self.subtitle_writer.write(cues=cues, path=subtitles_path)
        _, subtitle_violations = lint_srt_file(
            subtitles_path,
            policy=self.defaults.subtitle_policy,
        )
        if subtitle_violations:
            details = "; ".join(
                f"cue {v.cue_index} [{v.rule}]: {v.message}" for v in subtitle_violations
            )
            raise PermanentTaskError(f"Subtitle policy validation failed: {details}")

        input_artifacts.append(
            {
                "kind": "subtitles",
                "filename": "subtitles/english.srt",
                "sha256": _sha256_file(subtitles_path),
            }
        )

        music_paths = context.upstream_artifacts.get("global.select_music_candidate", ())
        music_track_path = next(
            (
                p
                for p in music_paths
                if p.name.startswith("selected_music.")
                and p.suffix.lower() != ".json"
                and p.exists()
            ),
            None,
        )
        if music_track_path is not None:
            input_artifacts.append(
                {
                    "kind": "selected_music",
                    "filename": music_track_path.name,
                    "sha256": _sha256_file(music_track_path),
                }
            )

        formats = tuple(
            FinalExportFormatSpec(
                name=fmt.name,
                aspect_ratio=fmt.aspect_ratio,
                width=_parse_resolution(fmt)[0],
                height=_parse_resolution(fmt)[1],
            )
            for fmt in storyboard.outputs.formats
        )
        if not formats:
            formats = (
                FinalExportFormatSpec(
                    name="horizontal", aspect_ratio="16:9", width=1920, height=1080
                ),
                FinalExportFormatSpec(
                    name="vertical", aspect_ratio="9:16", width=1080, height=1920
                ),
            )

        framing: Literal["crop", "pad"] = (
            "pad" if self.defaults.framing_mode == "pad" else "crop"
        )
        total_duration_sec = max(
            cursor,
            sum(s.intended_duration_sec for s in ordered_shots),
        )
        try:
            export_result: FinalExportResult = self.final_exporter.export_final(
                FinalExportRequest(
                    run_id=context.run_id,
                    output_dir=context.staging_dir / "exports",
                    visuals_dir=context.staging_dir / "visuals",
                    music_dir=context.staging_dir / "music",
                    total_duration_sec=total_duration_sec,
                    narration_segments=narration_segments,
                    subtitles_path=subtitles_path,
                    formats=formats,
                    end_card_text=storyboard.end_card.text,
                    end_card_duration_sec=self.defaults.end_card_duration_sec,
                    framing_mode=framing,
                    audio_target_lufs=self.defaults.audio_target_lufs,
                    audio_max_true_peak_dbtp=self.defaults.audio_max_true_peak_dbtp,
                    audio_loudness_tolerance_lu=self.defaults.audio_loudness_tolerance_lu,
                    shot_videos=tuple(shot_videos),
                    music_track_path=music_track_path,
                    music_volume=self.music_defaults.volume,
                    music_fade_in_sec=self.music_defaults.fade_in_sec,
                    music_fade_out_sec=self.music_defaults.fade_out_sec,
                )
            )
        except RuntimeError as exc:
            raise PermanentTaskError(str(exc)) from exc

        manifest_path = context.staging_dir / "release_manifest.json"
        temp_manifest = context.staging_dir / ".release_manifest.json.tmp"
        manifest_payload: dict[str, Any] = {
            "schema_version": "1.0.0",
            "run_id": context.run_id,
            "project_id": storyboard.project.project_id,
            "created_at": datetime.now(UTC).isoformat(),
            "tool_versions": {
                "python": platform.python_version(),
                "ffmpeg": export_result.ffmpeg_version,
            },
            "source_fingerprints": {
                "assemble_final": context.fingerprint,
                **dict(sorted(context.upstream_hashes.items())),
            },
            "input_artifacts": input_artifacts,
            "subtitles": {
                "filename": "english.srt",
                "language": "en",
                "strategy": storyboard.subtitles.english_strategy,
                "cue_count": len(cues),
                "policy_passed": True,
                "policy": {
                    "max_cps": self.defaults.subtitle_policy.max_cps,
                    "max_line_length": self.defaults.subtitle_policy.max_line_length,
                    "max_lines_per_cue": self.defaults.subtitle_policy.max_lines_per_cue,
                    "min_cue_duration_sec": self.defaults.subtitle_policy.min_cue_duration_sec,
                    "max_cue_duration_sec": self.defaults.subtitle_policy.max_cue_duration_sec,
                },
            },
            "audio_mastering": {
                "target_lufs": export_result.loudness.target_lufs,
                "max_true_peak_dbtp": export_result.loudness.max_true_peak_dbtp,
                "tolerance_lu": export_result.loudness.tolerance_lu,
                "measured_integrated_lufs": round(
                    export_result.loudness.measured_integrated_lufs, 3
                ),
                "measured_true_peak_dbtp": round(export_result.loudness.measured_true_peak_dbtp, 3),
                "measured_lra": round(export_result.loudness.measured_lra, 3),
                "mastered_audio_filename": export_result.mastered_audio_path.name,
                "passed": export_result.loudness.passed,
                "validation_errors": list(export_result.loudness.validation_errors),
            },
            "exports": [
                {
                    "name": item.name,
                    "aspect_ratio": item.aspect_ratio,
                    "filename": item.output_path.name,
                    "width": item.width,
                    "height": item.height,
                    "codec": item.codec,
                    "fps": item.fps,
                    "duration_sec": round(item.duration_sec, 3),
                    "audio_codec": item.audio_codec,
                    "sample_rate": item.sample_rate,
                    "channels": item.channels,
                    "subtitle_style": item.subtitle_style,
                    "framing_mode": item.framing_mode,
                    "end_card_included": item.end_card_included,
                    "validation_passed": item.validation_passed,
                    "sha256": item.sha256,
                }
                for item in export_result.exports
            ],
            "validation_passed": (
                export_result.loudness.passed
                and all(item.validation_passed for item in export_result.exports)
            ),
            "validation_errors": list(export_result.loudness.validation_errors),
        }
        temp_manifest.write_text(
            json.dumps(manifest_payload, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        temp_manifest.replace(manifest_path)

        output_paths = [
            *(item.output_path for item in export_result.exports),
            export_result.mastered_audio_path,
            subtitles_path,
            manifest_path,
        ]
        return WorkflowTaskOutput(
            output_paths=tuple(output_paths),
            metadata=manifest_payload,
            input_summary={
                "project_id": storyboard.project.project_id,
                "export_count": len(export_result.exports),
                "measured_lufs": round(export_result.loudness.measured_integrated_lufs, 3),
                "measured_true_peak_dbtp": round(
                    export_result.loudness.measured_true_peak_dbtp, 3
                ),
            },
        )


class ExportFinalUseCase:
    """Executes the Phase 3 final mastering, dual-aspect export, and release manifest workflow."""

    def __init__(
        self,
        workflow_engine: WorkflowEnginePort,
        image_generator: ImageGeneratorPort,
        video_generator: VideoGeneratorPort,
        music_generator: MusicGeneratorPort,
        selection_store: MusicSelectionStorePort,
        speech_generator: SpeechGeneratorPort,
        subtitle_writer: SubtitleWriterPort,
        final_exporter: FinalExporterPort,
        image_defaults: ImageGenerationDefaults,
        music_defaults: MusicGenerationDefaults,
        export_defaults: FinalExportDefaults | None = None,
        asset_root: Path | None = None,
        video_validator: Callable[[Path], ValidatedVideoMetadata] | None = None,
        audio_validator: Callable[[Path], tuple[bool, float, int, int, str | None]] | None = None,
    ) -> None:
        self.workflow_engine = workflow_engine
        self.image_generator = image_generator
        self.video_generator = video_generator
        self.music_generator = music_generator
        self.selection_store = selection_store
        self.speech_generator = speech_generator
        self.subtitle_writer = subtitle_writer
        self.final_exporter = final_exporter
        self.image_defaults = image_defaults
        self.music_defaults = music_defaults
        self.export_defaults = export_defaults or FinalExportDefaults()
        self.asset_root = (asset_root or Path.cwd()).resolve()
        self.video_validator = video_validator
        self.audio_validator = audio_validator

    def run(
        self,
        storyboard: Storyboard,
        *,
        force: bool = False,
        resume_run_id: str | None = None,
    ) -> ExportFinalOutput:
        handlers: dict[str, WorkflowTaskHandler] = {
            "validate_storyboard": GenerateKeyframesUseCase._validate_handler_static,
            "prepare_reference_sheet": PrepareReferenceSheetTaskHandler(
                image_generator=self.image_generator,
                defaults=self.image_defaults,
                asset_root=self.asset_root,
            ),
            "generate_keyframe": GenerateKeyframeTaskHandler(
                image_generator=self.image_generator,
                defaults=self.image_defaults,
                asset_root=self.asset_root,
            ),
            "generate_motion_video": GenerateMotionVideoTaskHandler(
                video_generator=self.video_generator,
                defaults=self.image_defaults,
                asset_root=self.asset_root,
                video_validator=self.video_validator,
            ),
            "generate_music_candidates": GenerateMusicCandidatesTaskHandler(
                music_generator=self.music_generator,
                defaults=self.music_defaults,
                audio_validator=self.audio_validator,
            ),
            "select_music_candidate": SelectMusicCandidateTaskHandler(
                selection_store=self.selection_store,
                allow_default_selection=self.music_defaults.allow_default_selection,
            ),
            "generate_narration": GenerateNarrationTaskHandler(self.speech_generator),
            "build_subtitle_timing": BuildSubtitleTimingTaskHandler(),
            "assemble_final": AssembleFinalTaskHandler(
                final_exporter=self.final_exporter,
                subtitle_writer=self.subtitle_writer,
                defaults=self.export_defaults,
                music_defaults=self.music_defaults,
            ),
        }
        try:
            result: WorkflowExecutionResult = self.workflow_engine.execute(
                WorkflowExecutionRequest(
                    storyboard=storyboard,
                    task_handlers=handlers,
                    max_concurrency=1,
                    target_stages=("assemble_final",),
                    force=force,
                    resume_run_id=resume_run_id,
                )
            )
        finally:
            self.image_generator.release()
            self.video_generator.release()
            self.music_generator.release()

        exports: dict[str, str] = {}
        release_manifest_path: str | None = None
        mastered_audio_path: str | None = None
        loudness: dict[str, Any] = {}

        asm_rec = result.get_task("global.assemble_final")
        if asm_rec is not None and asm_rec.output_paths:
            for p in asm_rec.output_paths:
                if p.name == "release_manifest.json" and p.exists():
                    release_manifest_path = str(p)
                    manifest_data = json.loads(p.read_text(encoding="utf-8"))
                    loudness = dict(manifest_data.get("audio_mastering", {}))
                elif p.name == "final_16_9.mp4":
                    exports["16:9"] = str(p)
                elif p.name == "final_9_16.mp4":
                    exports["9:16"] = str(p)
                elif p.name == "narration_music_mastered.wav":
                    mastered_audio_path = str(p)

        return ExportFinalOutput(
            run_id=result.run_id,
            status=result.status,
            resumed=result.resumed,
            succeeded_count=result.succeeded_count,
            cached_count=result.cached_count,
            failed_count=result.failed_count,
            excluded_count=result.excluded_count,
            exports=exports,
            release_manifest_path=release_manifest_path,
            mastered_audio_path=mastered_audio_path,
            loudness=loudness,
            warnings=result.warnings,
        )
