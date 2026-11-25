from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class RadioCutAssembleRequest:
    run_id: str
    total_duration_sec: float
    narration_segments: list[Path]
    subtitles_path: Path
    output_dir: Path
    visuals_dir: Path
    music_dir: Path
    shot_images: tuple[tuple[Path, float], ...] | None = None
    shot_videos: tuple[tuple[Path | None, Path | None, float], ...] | None = None
    music_track_path: Path | None = None
    music_volume: float = 0.15
    music_fade_in_sec: float = 0.5
    music_fade_out_sec: float = 1.0


@dataclass(frozen=True)
class RadioCutAssembleResult:
    visual_path: Path
    music_path: Path
    narration_mix_path: Path
    output_video_path: Path
    measured_duration_sec: float
    visual_paths: tuple[Path, ...] = ()


class RadioCutAssemblerPort(Protocol):
    def assemble(self, request: RadioCutAssembleRequest) -> RadioCutAssembleResult:
        ...
