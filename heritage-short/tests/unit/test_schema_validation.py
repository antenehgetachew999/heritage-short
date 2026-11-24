import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator


def _schema() -> dict:
    return json.loads(Path("schema/storyboard.schema.json").read_text(encoding="utf-8"))


def _fixture(name: str) -> dict:
    return json.loads(Path("tests/fixtures") .joinpath(name).read_text(encoding="utf-8"))


def test_schema_accepts_valid_storyboard() -> None:
    validator = Draft202012Validator(_schema())
    errors = list(validator.iter_errors(_fixture("storyboard_valid.json")))
    assert not errors


@pytest.mark.parametrize(
    "fixture_name",
    [
        "storyboard_invalid_missing_required.json",
        "storyboard_invalid_enum.json",
    ],
)
def test_schema_rejects_invalid_storyboards(fixture_name: str) -> None:
    validator = Draft202012Validator(_schema())
    errors = list(validator.iter_errors(_fixture(fixture_name)))
    assert errors
