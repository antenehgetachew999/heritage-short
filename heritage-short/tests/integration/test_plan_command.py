import json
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


def test_plan_creates_manifest_and_planned_artifacts(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        ["plan", "tests/fixtures/storyboard_valid.json"],
        env=_env(tmp_path),
    )
    assert result.exit_code == 0

    payload = json.loads(result.stdout)
    manifest_path = Path(payload["run_manifest_path"])
    planned_path = Path(payload["planned_artifacts_path"])

    assert manifest_path.exists()
    assert planned_path.exists()

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    planned = json.loads(planned_path.read_text(encoding="utf-8"))

    assert manifest["mode"] == "plan"
    assert isinstance(planned, list)
    assert payload["provider_calls"] == 0
