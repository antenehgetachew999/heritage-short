from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class StoryboardGenerationRequest:
    story_input: str
    language: str = "en"


@dataclass(frozen=True)
class StoryboardGenerationResult:
    storyboard_payload: dict[str, Any]
    provider: str
    model: str
    operation: str
    prompt_version: str
    parameters: dict[str, Any]
    latency_ms: int | None
    cost_basis: str


class StoryboardGeneratorPort(Protocol):
    def generate_draft(self, request: StoryboardGenerationRequest) -> StoryboardGenerationResult:
        ...
