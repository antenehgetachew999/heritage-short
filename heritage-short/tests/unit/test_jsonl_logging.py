import json
from pathlib import Path

from heritage_short.infrastructure.logging_jsonl import JsonlLogger


def test_jsonl_append_and_parse(tmp_path: Path) -> None:
    log_path = tmp_path / "runs.jsonl"
    logger = JsonlLogger(log_path)

    logger.append({"event": "one", "run_id": "r1"})
    logger.append({"event": "two", "run_id": "r1"})

    lines = log_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    parsed = [json.loads(line) for line in lines]
    assert parsed[0]["event"] == "one"
    assert parsed[1]["event"] == "two"


def test_jsonl_redacts_sensitive_fields(tmp_path: Path) -> None:
    log_path = tmp_path / "runs.jsonl"
    logger = JsonlLogger(log_path)

    logger.append(
        {
            "event": "test",
            "api_key": "abc",
            "authorization": "Bearer token",
            "nested": {"secret_token": "x"},
        }
    )

    payload = json.loads(log_path.read_text(encoding="utf-8").strip())
    assert payload["api_key"] == "***REDACTED***"
    assert payload["authorization"] == "***REDACTED***"
    assert payload["nested"]["secret_token"] == "***REDACTED***"
