from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError as JsonSchemaValidationError
from pydantic import ValidationError as PydanticValidationError

from heritage_short.domain.errors import DomainValidationError, SchemaValidationError
from heritage_short.domain.models import Storyboard


@dataclass(frozen=True)
class ValidationResult:
    storyboard: Storyboard
    raw_data: dict[str, Any]


class StoryboardValidator:
    def __init__(self, schema_path: Path) -> None:
        self.schema_path = schema_path

    def validate_file(self, storyboard_path: Path) -> ValidationResult:
        raw_data = json.loads(storyboard_path.read_text(encoding="utf-8"))
        self.validate_schema(raw_data)
        storyboard = self.validate_domain(raw_data)
        return ValidationResult(storyboard=storyboard, raw_data=raw_data)

    def validate_schema(self, payload: dict[str, Any]) -> None:
        schema = json.loads(self.schema_path.read_text(encoding="utf-8"))
        validator = Draft202012Validator(schema)
        errors = sorted(validator.iter_errors(payload), key=lambda item: list(item.path))
        if errors:
            message = self._format_schema_errors(errors)
            raise SchemaValidationError(message)

    def validate_domain(self, payload: dict[str, Any]) -> Storyboard:
        try:
            return Storyboard.model_validate(payload)
        except PydanticValidationError as exc:
            raise DomainValidationError(str(exc)) from exc

    @staticmethod
    def _format_schema_errors(errors: list[JsonSchemaValidationError]) -> str:
        messages: list[str] = []
        for err in errors:
            path = ".".join(str(part) for part in err.path) or "<root>"
            messages.append(f"{path}: {err.message}")
        return "Schema validation failed: " + " | ".join(messages)
