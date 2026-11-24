from __future__ import annotations

import json
from pathlib import Path

import pytest

from heritage_short.adapters.filesystem.run_repository import RunRepository
from heritage_short.adapters.mock.storyboard_generator import MockStoryboardGenerator
from heritage_short.application.approve_storyboard import ApproveStoryboardUseCase
from heritage_short.application.generate_storyboard_draft import GenerateStoryboardDraftUseCase
from heritage_short.application.validate_storyboard import StoryboardValidator
from heritage_short.domain.errors import SchemaValidationError


def _validator() -> StoryboardValidator:
    return StoryboardValidator(schema_path=Path("schema/storyboard.schema.json"))


def test_approve_storyboard_transition_to_approved(tmp_path: Path) -> None:
    run_repo = RunRepository(runtime_dir=tmp_path / "pipeline-data")
    generator = GenerateStoryboardDraftUseCase(
        generator=MockStoryboardGenerator(),
        validator=_validator(),
        run_repository=run_repo,
    )
    draft = generator.run("A family story of resilience and learning.")

    approver = ApproveStoryboardUseCase(validator=_validator(), run_repository=run_repo)
    approved = approver.run(draft.draft_storyboard_path)

    assert approved.approved is True
    state = json.loads(draft.draft_state_path.read_text(encoding="utf-8"))
    assert state["status"] == "approved"
    assert state["approved"] is True
    assert state["approved_at"]


def test_approve_storyboard_rejects_missing_draft(tmp_path: Path) -> None:
    run_repo = RunRepository(runtime_dir=tmp_path / "pipeline-data")
    approver = ApproveStoryboardUseCase(validator=_validator(), run_repository=run_repo)

    with pytest.raises(FileNotFoundError):
        approver.run(tmp_path / "does-not-exist.json")


def test_approve_storyboard_rejects_invalid_draft(tmp_path: Path) -> None:
    run_repo = RunRepository(runtime_dir=tmp_path / "pipeline-data")
    draft_dir = run_repo.drafts_dir / "draft_bad"
    draft_dir.mkdir(parents=True, exist_ok=False)
    storyboard_path = draft_dir / "storyboard.json"
    storyboard_path.write_text('{"schema_version":"1.0.0"}', encoding="utf-8")
    state_path = draft_dir / "draft_state.json"
    state_path.write_text(
        json.dumps(
            {
                "draft_id": "draft_bad",
                "status": "draft",
                "approved": False,
                "approved_at": None,
                "storyboard_path": str(storyboard_path),
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    approver = ApproveStoryboardUseCase(validator=_validator(), run_repository=run_repo)

    with pytest.raises(SchemaValidationError):
        approver.run(storyboard_path)
