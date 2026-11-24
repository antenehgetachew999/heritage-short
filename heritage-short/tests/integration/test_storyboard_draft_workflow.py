from __future__ import annotations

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


def test_draft_generation_approval_and_film_gate(tmp_path: Path) -> None:
    env = _env(tmp_path)

    generate = runner.invoke(
        app,
        ["generate-draft", "My father rebuilt his workshop with patience and hope."],
        env=env,
    )
    assert generate.exit_code == 0, generate.stderr
    draft_payload = json.loads(generate.stdout)
    draft_storyboard_path = Path(draft_payload["draft_storyboard_path"])

    assert draft_storyboard_path.exists()

    blocked_film = runner.invoke(app, ["film", str(draft_storyboard_path)], env=env)
    assert blocked_film.exit_code == 1
    assert "not approved" in blocked_film.stderr.lower()

    approve = runner.invoke(app, ["approve-draft", str(draft_storyboard_path)], env=env)
    assert approve.exit_code == 0, approve.stderr
    approval_payload = json.loads(approve.stdout)
    assert approval_payload["approved"] is True

    film = runner.invoke(app, ["film", str(draft_storyboard_path)], env=env)
    assert film.exit_code == 0, film.stderr
    film_payload = json.loads(film.stdout)
    output_video = Path(film_payload["output_video_path"])
    assert output_video.exists()
    assert output_video.stat().st_size > 0
