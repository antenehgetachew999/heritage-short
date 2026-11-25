from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from heritage_short.adapters.ffmpeg.audio_validation import validate_audio_file_ffmpeg
from heritage_short.adapters.ffmpeg.basic_assembler import BasicFfmpegRadioCutAssembler
from heritage_short.adapters.ffmpeg.final_assembler import FfmpegFinalExporter
from heritage_short.adapters.ffmpeg.video_validation import validate_video_file
from heritage_short.adapters.filesystem.artifact_repository import ArtifactRepository
from heritage_short.adapters.filesystem.jsonl_event_sink import JsonlWorkflowEventSink
from heritage_short.adapters.filesystem.music_selection_store import FilesystemMusicSelectionStore
from heritage_short.adapters.filesystem.run_repository import RunRepository
from heritage_short.adapters.filesystem.workflow_state_store import FilesystemWorkflowStateStore
from heritage_short.adapters.hosted.fal_music_generator import FalMusicGenerator
from heritage_short.adapters.hosted.fal_video_generator import FalVideoGenerator
from heritage_short.adapters.local.cinematic_video_generator import LocalCinematicVideoGenerator
from heritage_short.adapters.local.sd15_image_generator import StableDiffusion15ImageGenerator
from heritage_short.adapters.local.soundtrack_provider import (
    LocalBundledMusicGenerator,
    LocalProceduralMusicGenerator,
)
from heritage_short.adapters.local.speech_generator import LocalSpeechGenerator
from heritage_short.adapters.mock.image_generator import MockImageGenerator
from heritage_short.adapters.mock.music_generator import MockMusicGenerator
from heritage_short.adapters.mock.speech_generator import MockSpeechGenerator
from heritage_short.adapters.mock.storyboard_generator import MockStoryboardGenerator
from heritage_short.adapters.mock.video_generator import MockVideoGenerator
from heritage_short.adapters.subtitles.srt_writer import SrtSubtitleWriter
from heritage_short.application.approve_storyboard import ApproveStoryboardUseCase
from heritage_short.application.build_plan import PlanBuilder
from heritage_short.application.export_final import ExportFinalUseCase, FinalExportDefaults
from heritage_short.application.generate_keyframes import (
    GenerateKeyframesUseCase,
    GenerateVideosUseCase,
    ImageGenerationDefaults,
)
from heritage_short.application.generate_music import (
    GenerateMusicUseCase,
    MusicGenerationDefaults,
)
from heritage_short.application.generate_storyboard_draft import GenerateStoryboardDraftUseCase
from heritage_short.application.ports.workflow_engine import WorkflowEnginePort
from heritage_short.application.run_benchmark import RunBenchmarkUseCase
from heritage_short.application.run_film import RunFilmUseCase
from heritage_short.application.validate_storyboard import StoryboardValidator
from heritage_short.domain.subtitles import SubtitlePolicyConfig
from heritage_short.infrastructure.logging_jsonl import JsonlLogger
from heritage_short.infrastructure.settings import Settings
from heritage_short.ports.image_generator import ImageGeneratorPort
from heritage_short.ports.music_generator import MusicGeneratorPort
from heritage_short.ports.speech_generator import SpeechGeneratorPort
from heritage_short.ports.video_generator import VideoGeneratorPort
from heritage_short.workflow.dag_builder import WorkflowDagBuilder
from heritage_short.workflow.executor import WorkflowExecutor
from heritage_short.workflow.retry import RetryPolicy


@dataclass(frozen=True)
class Services:
    settings: Settings
    validator: StoryboardValidator
    planner: PlanBuilder
    workflow_engine: WorkflowEnginePort
    draft_generator: GenerateStoryboardDraftUseCase
    draft_approver: ApproveStoryboardUseCase
    film_runner: RunFilmUseCase
    keyframe_generator: GenerateKeyframesUseCase
    video_generator: VideoGeneratorPort
    video_runner: GenerateVideosUseCase
    music_runner: GenerateMusicUseCase
    export_runner: ExportFinalUseCase
    benchmark_runner: RunBenchmarkUseCase
    logger: JsonlLogger


def build_services(project_root: Path | None = None) -> Services:
    root = project_root or Path.cwd()
    settings = Settings()

    runtime_dir = settings.resolve_path(settings.runtime_dir, root)
    schema_path = settings.resolve_path(settings.schema_path, root)
    runs_jsonl_path = settings.resolve_path(settings.runs_jsonl, root)
    local_tts_cache_dir = settings.resolve_path(settings.local_tts_cache_dir, root)
    image_cache_dir = settings.resolve_path(settings.image_cache_dir, root)

    validator = StoryboardValidator(schema_path=schema_path)
    run_repository = RunRepository(runtime_dir=runtime_dir)
    artifact_repository = ArtifactRepository(runtime_dir=runtime_dir)
    music_selection_store = FilesystemMusicSelectionStore(runtime_dir=runtime_dir)
    narration_provider_config = (
        {
            "provider": "local",
            "amharic_model_id": settings.local_tts_amharic_model_id,
            "english_model_id": settings.local_tts_english_model_id,
            "english_voice": settings.local_tts_english_voice,
            "english_lang_code": settings.local_tts_english_lang_code,
        }
        if settings.speech_provider == "local"
        else {"provider": "mock", "model": "mock-offline"}
    )
    image_provider_config = (
        {
            "provider": "local-sd15",
            "model": settings.image_model_id,
            "revision": settings.image_model_revision,
            "device": settings.image_device,
        }
        if settings.image_provider == "local"
        else {"provider": "mock", "model": "mock-image-v1", "revision": "offline"}
    )
    image_stage_params = {
        "width": settings.image_width,
        "height": settings.image_height,
        "aspect_ratio": f"{settings.image_width}:{settings.image_height}",
        "num_inference_steps": settings.image_inference_steps,
        "guidance_scale": settings.image_guidance_scale,
        "default_seed": settings.image_default_seed,
        "default_negative_prompt": settings.image_default_negative_prompt,
    }
    keyframe_stage_params = {
        **image_stage_params,
        "conditioning_mode": settings.image_conditioning_mode,
        "reference_style_fidelity": settings.image_reference_style_fidelity,
        "conditioning_fallback": settings.image_conditioning_fallback,
        "conditioning_version": (
            "reference_adain_v1"
            if settings.image_conditioning_mode == "reference_adain"
            else "none"
        ),
    }
    if settings.video_provider == "fal":
        video_provider_config = {
            "provider": "fal",
            "model": settings.video_model_id,
            "revision": "queue-v1",
        }
    elif settings.video_provider == "local":
        video_provider_config = {
            "provider": "local-ffmpeg",
            "model": "ffmpeg-cinematic-v1",
            "revision": "offline",
        }
    else:
        video_provider_config = {
            "provider": "mock",
            "model": "ffmpeg-ken-burns-v1",
            "revision": "offline",
        }
    video_stage_params = {
        "width": settings.image_width,
        "height": settings.image_height,
        "default_seed": settings.image_default_seed,
        "camera_motion": settings.video_camera_motion,
        "fade_duration_sec": settings.video_fade_duration_sec,
    }
    if settings.music_provider == "fal":
        music_provider_config = {
            "provider": "fal",
            "model": settings.music_model_id,
            "revision": "queue-v1",
        }
    elif settings.music_provider == "local":
        music_provider_config = {
            "provider": "local-bundled",
            "model": "bundled-royalty-free-v1",
            "revision": "offline",
        }
    elif settings.music_provider == "procedural":
        music_provider_config = {
            "provider": "local-procedural",
            "model": "procedural-synth-v1",
            "revision": "offline",
        }
    else:
        music_provider_config = {
            "provider": "mock",
            "model": "mock-instrumental-synth-v1",
            "revision": "offline",
        }
    dag_builder = WorkflowDagBuilder(
        cache_root=runtime_dir / "cache" / "tasks",
        asset_root=root,
        stage_provider_configs={
            "generate_narration": narration_provider_config,
            "prepare_reference_sheet": image_provider_config,
            "generate_keyframe": image_provider_config,
            "generate_motion_video": video_provider_config,
            "generate_music_candidates": music_provider_config,
            "assemble_final": {
                "provider": "ffmpeg",
                "ffmpeg_bin": settings.ffmpeg_bin or "auto",
            },
        },
        stage_parameters={
            "prepare_reference_sheet": image_stage_params,
            "generate_keyframe": keyframe_stage_params,
            "generate_motion_video": video_stage_params,
            "generate_music_candidates": {
                "candidate_count": settings.music_candidate_count,
                "default_seed": settings.music_default_seed,
            },
            "assemble_final": {
                "audio_target_lufs": settings.audio_target_lufs,
                "audio_max_true_peak_dbtp": settings.audio_max_true_peak_dbtp,
                "audio_loudness_tolerance_lu": settings.audio_loudness_tolerance_lu,
                "export_framing_mode": settings.export_framing_mode,
                "export_end_card_duration_sec": settings.export_end_card_duration_sec,
                "subtitle_max_cps": settings.subtitle_max_cps,
                "subtitle_max_line_length": settings.subtitle_max_line_length,
                "subtitle_max_lines_per_cue": settings.subtitle_max_lines_per_cue,
                "subtitle_min_cue_duration_sec": settings.subtitle_min_cue_duration_sec,
                "subtitle_max_cue_duration_sec": settings.subtitle_max_cue_duration_sec,
                "music_volume": settings.music_volume,
                "music_fade_in_sec": settings.music_fade_in_sec,
                "music_fade_out_sec": settings.music_fade_out_sec,
            },
        },
        music_selection_lookup=music_selection_store.get_selected_candidate_id,
    )
    retry_policy = RetryPolicy(
        max_attempts=settings.workflow_retry_max_attempts,
        base_delay_sec=settings.workflow_retry_base_delay_sec,
        max_delay_sec=settings.workflow_retry_max_delay_sec,
    )
    logger = JsonlLogger(file_path=runs_jsonl_path)
    artifacts_root = runtime_dir / "cache" / "artifacts"
    state_store = FilesystemWorkflowStateStore(
        runtime_dir=runtime_dir,
        artifacts_root=artifacts_root,
    )
    event_sink = JsonlWorkflowEventSink(logger=logger)
    workflow_engine: WorkflowEnginePort = WorkflowExecutor(
        dag_builder=dag_builder,
        artifacts_root=artifacts_root,
        staging_root=runtime_dir / "tmp" / "workflow",
        default_max_concurrency=settings.workflow_max_concurrency,
        retry_policy=retry_policy,
        state_store=state_store,
        event_sink=event_sink,
    )
    planner = PlanBuilder(
        run_repository=run_repository,
        artifact_repository=artifact_repository,
        workflow_engine=workflow_engine,
    )
    storyboard_generator = MockStoryboardGenerator()
    draft_generator = GenerateStoryboardDraftUseCase(
        generator=storyboard_generator,
        validator=validator,
        run_repository=run_repository,
    )
    draft_approver = ApproveStoryboardUseCase(
        validator=validator,
        run_repository=run_repository,
    )
    speech_generator: SpeechGeneratorPort
    if settings.speech_provider == "local":
        speech_generator = LocalSpeechGenerator.from_model_settings(
            amharic_model_id=settings.local_tts_amharic_model_id,
            english_model_id=settings.local_tts_english_model_id,
            cache_dir=local_tts_cache_dir,
            device_preference=settings.local_tts_device,
            english_voice=settings.local_tts_english_voice,
            english_lang_code=settings.local_tts_english_lang_code,
        )
    else:
        speech_generator = MockSpeechGenerator()
    subtitle_writer = SrtSubtitleWriter()
    assembler = BasicFfmpegRadioCutAssembler(ffmpeg_bin=settings.ffmpeg_bin)
    image_generator: ImageGeneratorPort
    if settings.image_provider == "local":
        image_generator = StableDiffusion15ImageGenerator(
            model_id=settings.image_model_id,
            revision=settings.image_model_revision,
            cache_dir=image_cache_dir,
            device_preference=settings.image_device,
        )
    else:
        image_generator = MockImageGenerator()

    video_generator: VideoGeneratorPort
    if settings.video_provider == "mock":
        video_generator = MockVideoGenerator(ffmpeg_bin=settings.ffmpeg_bin)
    elif settings.video_provider == "local":
        video_generator = LocalCinematicVideoGenerator(
            ffmpeg_bin=settings.ffmpeg_bin,
            fade_duration_sec=settings.video_fade_duration_sec,
            default_camera_motion=settings.video_camera_motion,
        )
    elif settings.video_provider == "fal":
        video_api_key = settings.resolve_video_api_key()
        if video_api_key is None:
            raise ValueError(
                "fal video provider requires HERITAGE_SHORT_VIDEO_API_KEY or FAL_KEY to be set."
            )
        video_generator = FalVideoGenerator(
            api_key=video_api_key,
            model_id=settings.video_model_id,
            poll_interval_sec=settings.video_poll_interval_sec,
            timeout_sec=settings.video_timeout_sec,
            ffmpeg_bin=settings.ffmpeg_bin,
        )
    else:
        raise ValueError(f"Unsupported video_provider: {settings.video_provider!r}")

    image_defaults = ImageGenerationDefaults(
        provider=settings.image_provider,
        width=settings.image_width,
        height=settings.image_height,
        num_inference_steps=settings.image_inference_steps,
        guidance_scale=settings.image_guidance_scale,
        default_seed=settings.image_default_seed,
        default_negative_prompt=settings.image_default_negative_prompt,
        conditioning_mode=settings.image_conditioning_mode,
        reference_style_fidelity=settings.image_reference_style_fidelity,
        conditioning_fallback=settings.image_conditioning_fallback,
    )
    keyframe_generator = GenerateKeyframesUseCase(
        workflow_engine=workflow_engine,
        image_generator=image_generator,
        defaults=image_defaults,
        asset_root=root,
    )
    video_runner = GenerateVideosUseCase(
        workflow_engine=workflow_engine,
        image_generator=image_generator,
        video_generator=video_generator,
        defaults=image_defaults,
        asset_root=root,
        video_validator=lambda path: validate_video_file(path, ffmpeg_bin=settings.ffmpeg_bin),
    )
    music_generator: MusicGeneratorPort
    if settings.music_provider == "mock":
        music_generator = MockMusicGenerator()
    elif settings.music_provider == "local":
        assets_dir = (
            settings.resolve_path(settings.music_assets_dir, root)
            if settings.music_assets_dir is not None
            else None
        )
        music_generator = LocalBundledMusicGenerator(
            assets_dir=assets_dir,
            ffmpeg_bin=settings.ffmpeg_bin,
            fade_in_sec=settings.music_fade_in_sec,
            fade_out_sec=settings.music_fade_out_sec,
        )
    elif settings.music_provider == "procedural":
        music_generator = LocalProceduralMusicGenerator()
    elif settings.music_provider == "fal":
        music_api_key = settings.resolve_music_api_key()
        if music_api_key is None:
            raise ValueError(
                "fal music provider requires HERITAGE_SHORT_MUSIC_API_KEY or FAL_KEY to be set."
            )
        music_generator = FalMusicGenerator(
            api_key=music_api_key,
            model_id=settings.music_model_id,
            poll_interval_sec=settings.music_poll_interval_sec,
            timeout_sec=settings.music_timeout_sec,
            ffmpeg_bin=settings.ffmpeg_bin,
        )
    else:
        raise ValueError(f"Unsupported music_provider: {settings.music_provider!r}")

    def _validate_audio(audio_path: Path) -> tuple[bool, float, int, int, str | None]:
        try:
            meta = validate_audio_file_ffmpeg(audio_path, ffmpeg_bin=settings.ffmpeg_bin)
            return True, meta.duration_sec, meta.sample_rate, meta.channels, None
        except ValueError as exc:
            return False, 0.0, 0, 0, str(exc)

    music_defaults = MusicGenerationDefaults(
        provider=settings.music_provider,
        candidate_count=settings.music_candidate_count,
        default_seed=settings.music_default_seed,
        volume=settings.music_volume,
        fade_in_sec=settings.music_fade_in_sec,
        fade_out_sec=settings.music_fade_out_sec,
    )
    music_runner = GenerateMusicUseCase(
        workflow_engine=workflow_engine,
        music_generator=music_generator,
        selection_store=music_selection_store,
        defaults=music_defaults,
        audio_validator=_validate_audio,
    )
    final_exporter = FfmpegFinalExporter(ffmpeg_bin=settings.ffmpeg_bin)
    export_defaults = FinalExportDefaults(
        audio_target_lufs=settings.audio_target_lufs,
        audio_max_true_peak_dbtp=settings.audio_max_true_peak_dbtp,
        audio_loudness_tolerance_lu=settings.audio_loudness_tolerance_lu,
        framing_mode=settings.export_framing_mode,
        end_card_duration_sec=settings.export_end_card_duration_sec,
        subtitle_policy=SubtitlePolicyConfig(
            max_cps=settings.subtitle_max_cps,
            max_line_length=settings.subtitle_max_line_length,
            max_lines_per_cue=settings.subtitle_max_lines_per_cue,
            min_cue_duration_sec=settings.subtitle_min_cue_duration_sec,
            max_cue_duration_sec=settings.subtitle_max_cue_duration_sec,
        ),
    )
    export_runner = ExportFinalUseCase(
        workflow_engine=workflow_engine,
        image_generator=image_generator,
        video_generator=video_generator,
        music_generator=music_generator,
        selection_store=music_selection_store,
        speech_generator=speech_generator,
        subtitle_writer=subtitle_writer,
        final_exporter=final_exporter,
        image_defaults=image_defaults,
        music_defaults=music_defaults,
        export_defaults=export_defaults,
        asset_root=root,
        video_validator=lambda path: validate_video_file(path, ffmpeg_bin=settings.ffmpeg_bin),
        audio_validator=_validate_audio,
    )
    film_runner = RunFilmUseCase(
        run_repository=run_repository,
        artifact_repository=artifact_repository,
        speech_generator=speech_generator,
        subtitle_writer=subtitle_writer,
        assembler=assembler,
        speech_provider=settings.speech_provider,
        keyframe_generator=keyframe_generator,
        video_generator=video_runner,
        music_generator=music_runner,
    )

    image_bench: dict[str, ImageGeneratorPort] = {"mock_baseline": MockImageGenerator()}
    if settings.image_provider != "mock":
        image_bench[f"configured_{settings.image_provider}"] = image_generator
    video_bench: dict[str, VideoGeneratorPort] = {
        "mock_ken_burns": MockVideoGenerator(ffmpeg_bin=settings.ffmpeg_bin)
    }
    if settings.video_provider != "mock":
        video_bench[f"configured_{settings.video_provider}"] = video_generator
    music_bench: dict[str, MusicGeneratorPort] = {"mock_synth": MockMusicGenerator()}
    if settings.music_provider != "mock":
        music_bench[f"configured_{settings.music_provider}"] = music_generator

    benchmark_runner = RunBenchmarkUseCase(
        runtime_dir=runtime_dir,
        image_generators=image_bench,
        video_generators=video_bench,
        music_generators=music_bench,
        image_defaults=image_defaults,
        music_defaults=music_defaults,
        ffmpeg_version=final_exporter._probe_ffmpeg_version(),
    )

    return Services(
        settings=settings,
        validator=validator,
        planner=planner,
        workflow_engine=workflow_engine,
        draft_generator=draft_generator,
        draft_approver=draft_approver,
        film_runner=film_runner,
        keyframe_generator=keyframe_generator,
        video_generator=video_generator,
        video_runner=video_runner,
        music_runner=music_runner,
        export_runner=export_runner,
        benchmark_runner=benchmark_runner,
        logger=logger,
    )
