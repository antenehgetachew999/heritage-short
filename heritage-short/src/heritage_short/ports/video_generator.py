from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol


@dataclass(frozen=True)
class VideoGenerationRequest:
    shot_id: str
    prompt: str
    output_path: Path
    negative_prompt: str | None = None
    visual_style: str | None = None
    continuity_notes: str | None = None
    character_context: tuple[str, ...] = ()
    reference_assets: tuple[Path, ...] = ()
    keyframe_image: Path | None = None
    motion_prompt: str | None = None
    duration_sec: float = 5.0
    fps: float = 30.0
    width: int = 512
    height: int = 512
    seed: int | None = None
    num_inference_steps: int = 25
    guidance_scale: float = 7.5
    draft_mode: bool = True


@dataclass(frozen=True)
class VideoGenerationResult:
    shot_id: str
    video_path: Path
    width: int
    height: int
    seed: int | None
    provider: str
    model: str | None
    revision: str | None
    device: str
    latency_ms: int
    parameters: dict[str, Any] = field(default_factory=dict)
    cost_basis: str = "not-applicable"
    limitations: tuple[str, ...] = ()
    fps: float = 30.0
    duration_sec: float = 5.0


@dataclass(frozen=True)
class ValidatedVideoMetadata:
    width: int
    height: int
    duration_sec: float
    fps: float | None
    codec: str


class VideoGeneratorPort(Protocol):
    def generate_video(self, request: VideoGenerationRequest) -> VideoGenerationResult:
        ...

    def release(self) -> None:
        ...