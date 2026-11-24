from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from heritage_short.application.ports.repositories import RunRepositoryPort
from heritage_short.application.validate_storyboard import StoryboardValidator


@dataclass(frozen=True)
class ApprovalOutput:
    draft_storyboard_path: Path
    draft_state_path: Path
    approved: bool
    approved_at: str

    def to_display_dict(self) -> dict[str, str | bool]:
        return {
            "draft_storyboard_path": str(self.draft_storyboard_path),
            "draft_state_path": str(self.draft_state_path),
            "approved": self.approved,
            "approved_at": self.approved_at,
        }


class ApproveStoryboardUseCase:
    def __init__(self, validator: StoryboardValidator, run_repository: RunRepositoryPort) -> None:
        self.validator = validator
        self.run_repository = run_repository

    def run(self, draft_storyboard_path: Path) -> ApprovalOutput:
        if not draft_storyboard_path.exists():
            raise FileNotFoundError(f"Storyboard draft does not exist: {draft_storyboard_path}")

        state = self.run_repository.read_storyboard_draft_state(draft_storyboard_path)
        if state is None:
            raise RuntimeError(
                "Storyboard draft is missing persisted draft state and cannot be approved."
            )

        self.validator.validate_file(draft_storyboard_path)
        state_path = self.run_repository.approve_storyboard_draft(draft_storyboard_path)
        updated = self.run_repository.read_storyboard_draft_state(draft_storyboard_path)
        if updated is None or not updated.get("approved"):
            raise RuntimeError("Storyboard draft approval state was not persisted.")

        return ApprovalOutput(
            draft_storyboard_path=draft_storyboard_path,
            draft_state_path=state_path,
            approved=True,
            approved_at=str(updated.get("approved_at")),
        )
