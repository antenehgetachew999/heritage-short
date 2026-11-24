from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from heritage_short.adapters.ffmpeg.basic_assembler import BasicFfmpegRadioCutAssembler
from heritage_short.adapters.filesystem.artifact_repository import ArtifactRepository
from heritage_short.adapters.filesystem.run_repository import RunRepository
from heritage_short.adapters.local.speech_generator import LocalSpeechGenerator
from heritage_short.adapters.mock.speech_generator import MockSpeechGenerator
from heritage_short.adapters.mock.storyboard_generator import MockStoryboardGenerator
from heritage_short.adapters.subtitles.srt_writer import SrtSubtitleWriter
from heritage_short.application.approve_storyboard import ApproveStoryboardUseCase
from heritage_short.application.build_plan import PlanBuilder
from heritage_short.application.generate_storyboard_draft import GenerateStoryboardDraftUseCase
from heritage_short.application.run_film import RunFilmUseCase
from heritage_short.application.validate_storyboard import StoryboardValidator
from heritage_short.infrastructure.logging_jsonl import JsonlLogger
from heritage_short.infrastructure.settings import Settings
from heritage_short.ports.speech_generator import SpeechGeneratorPort
from heritage_short.workflow.dag_builder import WorkflowDagBuilder


@dataclass(frozen=True)
class Services:
    settings: Settings
    validator: StoryboardValidator
    planner: PlanBuilder
    draft_generator: GenerateStoryboardDraftUseCase
    draft_approver: ApproveStoryboardUseCase
    film_runner: RunFilmUseCase
    logger: JsonlLogger


def build_services(project_root: Path | None = None) -> Services:
    root = project_root or Path.cwd()
    settings = Settings()

    runtime_dir = settings.resolve_path(settings.runtime_dir, root)
    schema_path = settings.resolve_path(settings.schema_path, root)
    runs_jsonl_path = settings.resolve_path(settings.runs_jsonl, root)
    local_tts_cache_dir = settings.resolve_path(settings.local_tts_cache_dir, root)

    validator = StoryboardValidator(schema_path=schema_path)
    run_repository = RunRepository(runtime_dir=runtime_dir)
    artifact_repository = ArtifactRepository(runtime_dir=runtime_dir)
    workflow_engine = WorkflowDagBuilder(cache_root=runtime_dir / "cache" / "tasks")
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
    film_runner = RunFilmUseCase(
        run_repository=run_repository,
        artifact_repository=artifact_repository,
        speech_generator=speech_generator,
        subtitle_writer=subtitle_writer,
        assembler=assembler,
        speech_provider=settings.speech_provider,
    )
    logger = JsonlLogger(file_path=runs_jsonl_path)

    return Services(
        settings=settings,
        validator=validator,
        planner=planner,
        draft_generator=draft_generator,
        draft_approver=draft_approver,
        film_runner=film_runner,
        logger=logger,
    )
