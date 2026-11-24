from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from heritage_short.application.ports.repositories import ArtifactRepositoryPort, RunRepositoryPort
from heritage_short.domain.models import ArtifactMetadata, Storyboard
from heritage_short.ports.radio_cut_assembler import (
    RadioCutAssembleRequest,
    RadioCutAssemblerPort,
)
from heritage_short.ports.speech_generator import (
    NarrationSegment,
    SpeechGeneratorPort,
    SpeechRequest,
)
from heritage_short.ports.subtitle_writer import SubtitleCue, SubtitleWriterPort


@dataclass(frozen=True)
class FilmRunOutput:
    run_id: str
    output_video_path: Path
    subtitles_path: Path
    run_manifest_path: Path
    artifacts_manifest_path: Path
    run_summary_path: Path
    measured_duration_sec: float
    expected_duration_sec: float
    provider_calls: int
    speech_provider: str

    def to_display_dict(self) -> dict[str, str | int | float]:
        return {
            "run_id": self.run_id,
            "provider_calls": self.provider_calls,
            "speech_provider": self.speech_provider,
            "expected_duration_sec": round(self.expected_duration_sec, 3),
            "measured_duration_sec": round(self.measured_duration_sec, 3),
            "output_video_path": str(self.output_video_path),
            "subtitles_path": str(self.subtitles_path),
            "run_manifest_path": str(self.run_manifest_path),
            "artifacts_manifest_path": str(self.artifacts_manifest_path),
            "run_summary_path": str(self.run_summary_path),
        }


class RunFilmUseCase:
    def __init__(
        self,
        run_repository: RunRepositoryPort,
        artifact_repository: ArtifactRepositoryPort,
        speech_generator: SpeechGeneratorPort,
        subtitle_writer: SubtitleWriterPort,
        assembler: RadioCutAssemblerPort,
        speech_provider: str = "mock",
    ) -> None:
        self.run_repository = run_repository
        self.artifact_repository = artifact_repository
        self.speech_generator = speech_generator
        self.subtitle_writer = subtitle_writer
        self.assembler = assembler
        self.speech_provider = speech_provider

    def run(self, storyboard: Storyboard, storyboard_path: Path) -> FilmRunOutput:
        self.run_repository.assert_storyboard_approved_for_film(storyboard_path)
        manifest = self.run_repository.create_run_manifest(
            storyboard_path=storyboard_path,
            schema_version=storyboard.schema_version,
        )

        run_dir = self.run_repository.runs_dir / manifest.run_id
        narration_dir = run_dir / "narration"
        subtitles_dir = run_dir / "subtitles"
        output_dir = run_dir / "outputs"
        visuals_dir = run_dir / "visuals"
        music_dir = run_dir / "music"

        try:
            requests = self._build_speech_requests(storyboard)
            segments = self.speech_generator.synthesize_batch(
                requests=requests,
                output_dir=narration_dir,
            )

            subtitles_path = subtitles_dir / "english.srt"
            cues = self._build_subtitle_cues(storyboard, segments)
            self.subtitle_writer.write(cues=cues, path=subtitles_path)

            expected_duration_sec = sum(shot.intended_duration_sec for shot in storyboard.shots)
            assemble_result = self.assembler.assemble(
                RadioCutAssembleRequest(
                    run_id=manifest.run_id,
                    total_duration_sec=expected_duration_sec,
                    narration_segments=[segment.audio_path for segment in segments],
                    subtitles_path=subtitles_path,
                    output_dir=output_dir,
                    visuals_dir=visuals_dir,
                    music_dir=music_dir,
                )
            )

            artifacts = self._build_artifacts(
                storyboard=storyboard,
                narration_segments=segments,
                subtitles_path=subtitles_path,
                visual_path=assemble_result.visual_path,
                music_path=assemble_result.music_path,
                output_video_path=assemble_result.output_video_path,
            )
            artifacts_manifest_path = self.artifact_repository.write_run_artifacts(
                run_id=manifest.run_id,
                artifacts=artifacts,
            )

            summary_path = self._write_summary(
                run_dir=run_dir,
                run_id=manifest.run_id,
                expected_duration_sec=expected_duration_sec,
                measured_duration_sec=assemble_result.measured_duration_sec,
                output_video_path=assemble_result.output_video_path,
                subtitles_path=subtitles_path,
                narration_segments=segments,
                speech_provider=self.speech_provider,
            )

            completed_manifest = manifest.model_copy(update={"status": "completed"})
            run_manifest_path = self.run_repository.write_manifest(completed_manifest)

            return FilmRunOutput(
                run_id=manifest.run_id,
                output_video_path=assemble_result.output_video_path,
                subtitles_path=subtitles_path,
                run_manifest_path=run_manifest_path,
                artifacts_manifest_path=artifacts_manifest_path,
                run_summary_path=summary_path,
                measured_duration_sec=assemble_result.measured_duration_sec,
                expected_duration_sec=expected_duration_sec,
                provider_calls=0,
                speech_provider=self.speech_provider,
            )
        except Exception as exc:
            failed_manifest = manifest.model_copy(update={"status": "failed", "notes": str(exc)})
            self.run_repository.write_manifest(failed_manifest)
            raise RuntimeError(f"Film run failed for run_id={manifest.run_id}: {exc}") from exc

    @staticmethod
    def _build_speech_requests(storyboard: Storyboard) -> list[SpeechRequest]:
        ordered_shots = sorted(storyboard.shots, key=lambda shot: shot.sequence)
        return [
            SpeechRequest(
                shot_id=shot.shot_id,
                text=shot.narration_text,
                language=storyboard.narration.language,
                voice=storyboard.narration.voice,
                style_instructions=storyboard.narration.style_instructions,
            )
            for shot in ordered_shots
        ]

    @staticmethod
    def _build_subtitle_cues(
        storyboard: Storyboard, narration_segments: list[NarrationSegment]
    ) -> list[SubtitleCue]:
        subtitle_map = {item.shot_id: item.text for item in storyboard.subtitles.english_subtitles}
        running = 0.0
        cues: list[SubtitleCue] = []
        for index, segment in enumerate(narration_segments, start=1):
            text = subtitle_map.get(segment.shot_id)
            if not text:
                shot = next(shot for shot in storyboard.shots if shot.shot_id == segment.shot_id)
                text = shot.narration_text
            start = running
            end = running + segment.duration_sec
            cues.append(SubtitleCue(index=index, start_sec=start, end_sec=end, text=text))
            running = end
        return cues

    @staticmethod
    def _build_artifacts(
        storyboard: Storyboard,
        narration_segments: list,
        subtitles_path: Path,
        visual_path: Path,
        music_path: Path,
        output_video_path: Path,
    ) -> list[ArtifactMetadata]:
        now = datetime.now(UTC)
        artifacts: list[ArtifactMetadata] = []
        for segment in narration_segments:
            artifacts.append(
                ArtifactMetadata(
                    artifact_id=f"narration_{segment.shot_id}",
                    kind="narration_segment",
                    shot_id=segment.shot_id,
                    planned=False,
                    created_at=now,
                    path=segment.audio_path,
                    metadata={"duration_sec": segment.duration_sec},
                )
            )

        artifacts.extend(
            [
                ArtifactMetadata(
                    artifact_id="subtitles_en",
                    kind="subtitles_srt",
                    planned=False,
                    created_at=now,
                    path=subtitles_path,
                    metadata={"language": "en", "strategy": storyboard.subtitles.english_strategy},
                ),
                ArtifactMetadata(
                    artifact_id="placeholder_visual",
                    kind="placeholder_visual",
                    planned=False,
                    created_at=now,
                    path=visual_path,
                    metadata={},
                ),
                ArtifactMetadata(
                    artifact_id="placeholder_music",
                    kind="placeholder_music",
                    planned=False,
                    created_at=now,
                    path=music_path,
                    metadata={},
                ),
                ArtifactMetadata(
                    artifact_id="radio_cut_video",
                    kind="film_radio_cut",
                    planned=False,
                    created_at=now,
                    path=output_video_path,
                    metadata={},
                ),
            ]
        )

        return artifacts

    @staticmethod
    def _write_summary(
        run_dir: Path,
        run_id: str,
        expected_duration_sec: float,
        measured_duration_sec: float,
        output_video_path: Path,
        subtitles_path: Path,
        narration_segments: list[NarrationSegment],
        speech_provider: str,
    ) -> Path:
        summary_path = run_dir / "run_summary.json"
        payload = {
            "run_id": run_id,
            "mode": "run",
            "provider_calls": 0,
            "speech_provider": speech_provider,
            "expected_duration_sec": expected_duration_sec,
            "measured_duration_sec": measured_duration_sec,
            "narration_segments": [
                {
                    "shot_id": seg.shot_id,
                    "duration_sec": seg.duration_sec,
                    "audio_path": str(seg.audio_path),
                }
                for seg in narration_segments
            ],
            "subtitles_path": str(subtitles_path),
            "output_video_path": str(output_video_path),
            "status": "completed",
            "created_at": datetime.now(UTC).isoformat(),
        }
        temp_path = summary_path.with_suffix(".json.tmp")
        temp_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        temp_path.replace(summary_path)
        return summary_path
