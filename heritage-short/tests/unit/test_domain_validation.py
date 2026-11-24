import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from heritage_short.domain.models import Storyboard


def _fixture(name: str) -> dict:
    return json.loads(Path("tests/fixtures") .joinpath(name).read_text(encoding="utf-8"))


def test_domain_accepts_valid_storyboard() -> None:
    model = Storyboard.model_validate(_fixture("storyboard_valid.json"))
    assert model.schema_version == "1.0.0"
    assert len(model.shots) == 2


def test_domain_rejects_duplicate_shot_ids() -> None:
    with pytest.raises(ValidationError):
        Storyboard.model_validate(_fixture("storyboard_invalid_duplicate_shot_id.json"))


def test_domain_rejects_duplicate_shot_ids_with_different_properties() -> None:
    with pytest.raises(ValidationError):
        Storyboard.model_validate(_fixture("storyboard_invalid_duplicate_shot_id_different_props.json"))


def test_domain_rejects_invalid_ordering() -> None:
    with pytest.raises(ValidationError):
        Storyboard.model_validate(_fixture("storyboard_invalid_order.json"))


def test_schema_and_domain_consistency_documented_difference() -> None:
    valid_data = _fixture("storyboard_valid.json")
    Storyboard.model_validate(valid_data)

    duplicate_ids = _fixture("storyboard_invalid_duplicate_shot_id.json")
    with pytest.raises(ValidationError):
        Storyboard.model_validate(duplicate_ids)
