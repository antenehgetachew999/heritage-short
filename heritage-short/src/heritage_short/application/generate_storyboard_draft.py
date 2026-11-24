from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from heritage_short.application.ports.repositories import RunRepositoryPort
from heritage_short.application.validate_storyboard import StoryboardValidator
from heritage_short.domain.models import Storyboard
from heritage_short.ports.storyboard_generator import (
    StoryboardGenerationRequest,
    StoryboardGeneratorPort,
)


@dataclass(frozen=True)
class StoryboardDraftOutput:
    draft_storyboard_path: Path
    draft_state_path: Path
    schema_version: str
    provider: str
    model: str
    operation: str
    prompt_version: str
    provider_calls: int

    def to_display_dict(self) -> dict[str, str | int]:
        return {
            "draft_storyboard_path": str(self.draft_storyboard_path),
            "draft_state_path": str(self.draft_state_path),
            "schema_version": self.schema_version,
            "provider": self.provider,
            "model": self.model,
            "operation": self.operation,
            "prompt_version": self.prompt_version,
            "provider_calls": self.provider_calls,
        }


class GenerateStoryboardDraftUseCase:
    def __init__(
        self,
        generator: StoryboardGeneratorPort,
        validator: StoryboardValidator,
        run_repository: RunRepositoryPort,
    ) -> None:
        self.generator = generator
        self.validator = validator
        self.run_repository = run_repository

    def run(self, story_input: str, language: str = "en") -> StoryboardDraftOutput:
        generation = self.generator.generate_draft(
            StoryboardGenerationRequest(story_input=story_input, language=language)
        )

        self.validator.validate_schema(generation.storyboard_payload)
        storyboard: Storyboard = self.validator.validate_domain(generation.storyboard_payload)

        generation_event = {
            "provider": generation.provider,
            "model": generation.model,
            "operation": generation.operation,
            "prompt_version": generation.prompt_version,
            "parameters": generation.parameters,
            "latency_ms": generation.latency_ms,
            "cost_basis": generation.cost_basis,
            "provider_calls": 0,
            "status": "success",
            "schema_version": storyboard.schema_version,
        }
        draft_storyboard_path, draft_state_path = self.run_repository.persist_storyboard_draft(
            storyboard_payload=generation.storyboard_payload,
            generation_event=generation_event,
            story_input=story_input,
        )

        return StoryboardDraftOutput(
            draft_storyboard_path=draft_storyboard_path,
            draft_state_path=draft_state_path,
            schema_version=storyboard.schema_version,
            provider=generation.provider,
            model=generation.model,
            operation=generation.operation,
            prompt_version=generation.prompt_version,
            provider_calls=0,
        )
