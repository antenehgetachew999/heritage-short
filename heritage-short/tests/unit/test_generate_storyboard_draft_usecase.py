from __future__ import annotations

from pathlib import Path

import pytest

from heritage_short.adapters.filesystem.run_repository import RunRepository
from heritage_short.adapters.mock.storyboard_generator import MockStoryboardGenerator
from heritage_short.application.generate_storyboard_draft import GenerateStoryboardDraftUseCase
from heritage_short.application.validate_storyboard import StoryboardValidator
from heritage_short.domain.errors import SchemaValidationError
from heritage_short.ports.storyboard_generator import (
    StoryboardGenerationRequest,
    StoryboardGenerationResult,
    StoryboardGeneratorPort,
)


class InvalidMockStoryboardGenerator(StoryboardGeneratorPort):
    def generate_draft(self, request: StoryboardGenerationRequest) -> StoryboardGenerationResult:
        payload = {"schema_version": "1.0.0"}
        return StoryboardGenerationResult(
            storyboard_payload=payload,
            provider="mock",
            model="mock-invalid",
            operation="generate_storyboard_draft",
            prompt_version="test.invalid",
            parameters={},
            latency_ms=0,
            cost_basis="not-applicable",
        )


def _validator() -> StoryboardValidator:
    return StoryboardValidator(schema_path=Path("schema/storyboard.schema.json"))


def test_generate_storyboard_draft_success(tmp_path: Path) -> None:
    use_case = GenerateStoryboardDraftUseCase(
        generator=MockStoryboardGenerator(),
        validator=_validator(),
        run_repository=RunRepository(runtime_dir=tmp_path / "pipeline-data"),
    )

    output = use_case.run(story_input="My grandmother taught us courage and patience.")

    assert output.provider_calls == 0
    assert output.draft_storyboard_path.exists()
    assert output.draft_state_path.exists()


def test_generate_storyboard_draft_rejects_invalid_payload(tmp_path: Path) -> None:
    use_case = GenerateStoryboardDraftUseCase(
        generator=InvalidMockStoryboardGenerator(),
        validator=_validator(),
        run_repository=RunRepository(runtime_dir=tmp_path / "pipeline-data"),
    )

    with pytest.raises(SchemaValidationError):
        use_case.run(story_input="invalid generation test")
