from pathlib import Path

import pytest

from heritage_short.application.validate_storyboard import StoryboardValidator
from heritage_short.domain.errors import DomainValidationError


def test_validate_file_rejects_duplicate_shot_ids() -> None:
    validator = StoryboardValidator(schema_path=Path("schema/storyboard.schema.json"))

    with pytest.raises(DomainValidationError):
        validator.validate_file(
            Path("tests/fixtures/storyboard_invalid_duplicate_shot_id_different_props.json")
        )
