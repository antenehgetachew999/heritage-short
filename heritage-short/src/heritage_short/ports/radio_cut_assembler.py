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


@dataclass(frozen=True)
class RadioCutAssembleResult:
    visual_path: Path
    music_path: Path
    narration_mix_path: Path
    output_video_path: Path
    measured_duration_sec: float


class RadioCutAssemblerPort(Protocol):
    def assemble(self, request: RadioCutAssembleRequest) -> RadioCutAssembleResult:
        ...
