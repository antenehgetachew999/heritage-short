from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from heritage_short.application.generate_keyframes import validate_png_file
from heritage_short.interfaces.cli.app import app

runner = CliRunner()


def _env(tmp_path: Path) -> dict[str, str]:
    return {
        "HERITAGE_SHORT_RUNTIME_DIR": str(tmp_path / "pipeline-data"),
        "HERITAGE_SHORT_RUNS_JSONL": str(tmp_path / "runs.jsonl"),
        "HERITAGE_SHORT_SCHEMA_PATH": str(Path("schema/storyboard.schema.json").resolve()),
    }


def test_cli_generate_keyframes_and_film_with_keyframes_e2e(tmp_path: Path) -> None:
    env = _env(tmp_path)

    # Generate keyframes for shot_001 only.
    kf_one = runner.invoke(
        app,
        ["generate-keyframes", "tests/fixtures/storyboard_valid.json", "--shot", "shot_001"],
        env=env,
    )
    assert kf_one.exit_code == 0, kf_one.stderr
    kf_one_payload = json.loads(kf_one.stdout)
    assert kf_one_payload["status"] == "succeeded"
    assert "shot_001" in kf_one_payload["generated_images"]
    assert "shot_002" not in kf_one_payload["generated_images"]
    validate_png_file(Path(kf_one_payload["generated_images"]["shot_001"]), 512, 512)

    # Run full film assembly using generated keyframe images instead of black placeholder visuals.
    film_res = runner.invoke(
        app,
        ["film", "tests/fixtures/storyboard_valid.json", "--with-keyframes"],
        env=env,
    )
    assert film_res.exit_code == 0, film_res.stderr
    film_payload = json.loads(film_res.stdout)
    output_video = Path(film_payload["output_video_path"])
    assert output_video.exists()
    assert output_video.stat().st_size > 0

    artifacts = json.loads(
        Path(film_payload["artifacts_manifest_path"]).read_text(encoding="utf-8")
    )
    kinds = {item["kind"] for item in artifacts}
    assert "keyframe_image" in kinds
    assert "keyframes_visual" in kinds
    assert "placeholder_visual" not in kinds
