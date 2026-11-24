from pathlib import Path

from typer.testing import CliRunner

from heritage_short.interfaces.cli.app import app

runner = CliRunner()


def _env(tmp_path: Path) -> dict[str, str]:
    return {
        "HERITAGE_SHORT_RUNTIME_DIR": str(tmp_path / "pipeline-data"),
        "HERITAGE_SHORT_RUNS_JSONL": str(tmp_path / "runs.jsonl"),
        "HERITAGE_SHORT_SCHEMA_PATH": str(Path("schema/storyboard.schema.json").resolve()),
    }


def test_validate_writes_log(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        ["validate", "tests/fixtures/storyboard_valid.json"],
        env=_env(tmp_path),
    )
    assert result.exit_code == 0
    log_path = tmp_path / "runs.jsonl"
    assert log_path.exists()
    assert log_path.read_text(encoding="utf-8").strip()
