from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REDACT_KEYS = {"api_key", "token", "secret", "password", "authorization"}


class JsonlLogger:
    def __init__(self, file_path: Path) -> None:
        self.file_path = file_path
        self.file_path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, event: dict[str, Any]) -> None:
        safe_event = self._redact(event)
        safe_event.setdefault("timestamp", datetime.now(UTC).isoformat())
        line = json.dumps(safe_event, ensure_ascii=False, sort_keys=True, default=self._serialize)
        with self.file_path.open("a", encoding="utf-8") as handle:
            handle.write(line)
            handle.write("\n")

    def _redact(self, payload: Any) -> Any:
        if isinstance(payload, dict):
            redacted: dict[str, Any] = {}
            for key, value in payload.items():
                key_lower = key.lower()
                if any(secret_key in key_lower for secret_key in REDACT_KEYS):
                    redacted[key] = "***REDACTED***"
                else:
                    redacted[key] = self._redact(value)
            return redacted
        if isinstance(payload, list):
            return [self._redact(item) for item in payload]
        return payload

    @staticmethod
    def _serialize(value: Any) -> Any:
        if isinstance(value, datetime):
            return value.isoformat()
        if isinstance(value, Path):
            return str(value)
        raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")
