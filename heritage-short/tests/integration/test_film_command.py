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


def test_film_command_generates_offline_radio_cut(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        ["film", "tests/fixtures/storyboard_valid.json"],
        env=_env(tmp_path),
    )
    assert result.exit_code == 0, result.stderr

    payload = json.loads(result.stdout)
    run_manifest_path = Path(payload["run_manifest_path"])
    artifacts_manifest_path = Path(payload["artifacts_manifest_path"])
    run_summary_path = Path(payload["run_summary_path"])
    output_video_path = Path(payload["output_video_path"])
    subtitles_path = Path(payload["subtitles_path"])

    assert run_manifest_path.exists()
    assert artifacts_manifest_path.exists()
    assert run_summary_path.exists()
    assert output_video_path.exists()
    assert output_video_path.stat().st_size > 0
    assert subtitles_path.exists()

    manifest = json.loads(run_manifest_path.read_text(encoding="utf-8"))
    assert manifest["mode"] == "run"
    assert manifest["status"] == "completed"

    artifacts = json.loads(artifacts_manifest_path.read_text(encoding="utf-8"))
    kinds = {item["kind"] for item in artifacts}
    assert "narration_segment" in kinds
    assert "subtitles_srt" in kinds
    assert "placeholder_music" in kinds
    assert "placeholder_visual" in kinds
    assert "film_radio_cut" in kinds

    summary = json.loads(run_summary_path.read_text(encoding="utf-8"))
    assert summary["provider_calls"] == 0
    assert summary["speech_provider"] == "mock"
    assert summary["status"] == "completed"
    assert abs(summary["expected_duration_sec"] - 22.0) < 0.001
    assert abs(summary["measured_duration_sec"] - summary["expected_duration_sec"]) <= 1.0

    srt_content = subtitles_path.read_text(encoding="utf-8")
    assert "shot_001" not in srt_content
    assert "narration one" in srt_content
