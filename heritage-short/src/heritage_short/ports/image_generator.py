from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol


@dataclass(frozen=True)
class ImageGenerationRequest:
    shot_id: str
    prompt: str
    output_path: Path
    negative_prompt: str | None = None
    visual_style: str | None = None
    continuity_notes: str | None = None
    character_context: tuple[str, ...] = ()
    reference_assets: tuple[Path, ...] = ()
    style_reference_image: Path | None = None
    character_reference_images: tuple[Path, ...] = ()
    conditioning_mode: str = "none"
    reference_style_fidelity: float = 0.5
    conditioning_fallback: str = "fail"
    width: int = 512
    height: int = 512
    seed: int | None = None
    num_inference_steps: int = 25
    guidance_scale: float = 7.5
    draft_mode: bool = True


@dataclass(frozen=True)
class ImageGenerationResult:
    shot_id: str
    image_path: Path
    width: int
    height: int
    seed: int | None
    provider: str
    model: str
    revision: str | None
    device: str
    latency_ms: int
    parameters: dict[str, Any] = field(default_factory=dict)
    cost_basis: str = "not-applicable"
    limitations: tuple[str, ...] = ()
    conditioning_requested: bool = False
    requested_conditioning_mode: str = "none"
    conditioning_applied: bool = False
    conditioning_mode: str = "none"
    fallback_reason: str | None = None


class ImageGeneratorPort(Protocol):
    def generate_image(self, request: ImageGenerationRequest) -> ImageGenerationResult:
        ...

    def release(self) -> None:
        ...
