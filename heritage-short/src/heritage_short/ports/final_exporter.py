from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol


@dataclass(frozen=True)
class FinalExportFormatSpec:
    name: str
    aspect_ratio: Literal["9:16", "16:9"]
    width: int
    height: int


@dataclass(frozen=True)
class FinalExportRequest:
    run_id: str
    output_dir: Path
    visuals_dir: Path
    music_dir: Path
    total_duration_sec: float
    narration_segments: list[Path]
    subtitles_path: Path
    formats: tuple[FinalExportFormatSpec, ...]
    end_card_text: str
    end_card_duration_sec: float = 3.0
    framing_mode: Literal["crop", "pad"] = "crop"
    audio_target_lufs: float = -16.0
    audio_max_true_peak_dbtp: float = -1.0
    audio_loudness_tolerance_lu: float = 2.0
    shot_images: tuple[tuple[Path, float], ...] | None = None
    shot_videos: tuple[tuple[Path | None, Path | None, float], ...] | None = None
    music_track_path: Path | None = None
    music_volume: float = 0.15
    music_fade_in_sec: float = 0.5
    music_fade_out_sec: float = 1.0


@dataclass(frozen=True)
class LoudnessReport:
    target_lufs: float
    max_true_peak_dbtp: float
    tolerance_lu: float
    measured_integrated_lufs: float
    measured_true_peak_dbtp: float
    measured_lra: float
    passed: bool
    validation_errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class FinalExportArtifact:
    name: str
    aspect_ratio: Literal["9:16", "16:9"]
    output_path: Path
    width: int
    height: int
    codec: str
    fps: float
    duration_sec: float
    audio_codec: str
    sample_rate: int
    channels: int
    subtitle_style: str
    framing_mode: Literal["crop", "pad"]
    end_card_included: bool
    validation_passed: bool
    sha256: str


@dataclass(frozen=True)
class FinalExportResult:
    exports: tuple[FinalExportArtifact, ...]
    loudness: LoudnessReport
    mastered_audio_path: Path
    visual_source_path: Path
    ffmpeg_version: str


class FinalExporterPort(Protocol):
    def export_final(self, request: FinalExportRequest) -> FinalExportResult:
        ...
