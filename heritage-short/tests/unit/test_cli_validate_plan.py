import json
from pathlib import Path
from typing import Any

from _pytest.monkeypatch import MonkeyPatch
from typer.testing import CliRunner

from heritage_short.interfaces.cli.app import app

runner = CliRunner()


def _env(tmp_path: Path) -> dict[str, str]:
    return {
        "HERITAGE_SHORT_RUNTIME_DIR": str(tmp_path / "pipeline-data"),
        "HERITAGE_SHORT_RUNS_JSONL": str(tmp_path / "runs.jsonl"),
        "HERITAGE_SHORT_SCHEMA_PATH": str(Path("schema/storyboard.schema.json").resolve()),
    }


def _local_env(tmp_path: Path) -> dict[str, str]:
    env = _env(tmp_path)
    env.update(
        {
            "HERITAGE_SHORT_SPEECH_PROVIDER": "local",
            "HERITAGE_SHORT_LOCAL_TTS_DEVICE": "cpu",
        }
    )
    return env


def test_validate_command_success(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        ["validate", "tests/fixtures/storyboard_valid.json"],
        env=_env(tmp_path),
    )
    assert result.exit_code == 0
    assert "succeeded" in result.stdout


def test_validate_command_failure(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        ["validate", "tests/fixtures/storyboard_invalid_missing_required.json"],
        env=_env(tmp_path),
    )
    assert result.exit_code == 1


def test_validate_command_duplicate_shot_id_failure(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        ["validate", "tests/fixtures/storyboard_invalid_duplicate_shot_id_different_props.json"],
        env=_env(tmp_path),
    )
    assert result.exit_code == 1
    assert "Duplicate shot_id" in result.stderr


def test_plan_command_deterministic_structure(tmp_path: Path) -> None:
    result_one = runner.invoke(
        app,
        ["plan", "tests/fixtures/storyboard_valid.json"],
        env=_env(tmp_path),
    )
    result_two = runner.invoke(
        app,
        ["plan", "tests/fixtures/storyboard_valid.json"],
        env=_env(tmp_path),
    )

    assert result_one.exit_code == 0
    assert result_two.exit_code == 0

    plan_one = json.loads(result_one.stdout)
    plan_two = json.loads(result_two.stdout)

    for volatile in ["run_id", "created_at", "run_manifest_path", "planned_artifacts_path"]:
        plan_one.pop(volatile, None)
        plan_two.pop(volatile, None)

    assert plan_one == plan_two
    assert plan_one["provider_calls"] == 0
    assert "task_cache_decisions" in plan_one
    assert isinstance(plan_one["task_cache_decisions"], list)
    assert plan_one["cache_hits"] + plan_one["cache_misses"] == plan_one["task_count"]


def test_plan_dry_run_does_not_write_cache_entries(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        ["plan", "tests/fixtures/storyboard_valid.json"],
        env=_env(tmp_path),
    )

    assert result.exit_code == 0
    cache_dir = tmp_path / "pipeline-data" / "cache" / "tasks"
    assert not cache_dir.exists()


def test_local_provider_mode_does_not_load_models_for_validate_or_plan(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    def _fail_load(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("local models should not be loaded for validate/plan")

    monkeypatch.setattr(
        "heritage_short.adapters.local.mms_amharic.MmsAmharicSpeechEngine._ensure_loaded",
        _fail_load,
    )
    monkeypatch.setattr(
        "heritage_short.adapters.local.kokoro_english.KokoroEnglishSpeechEngine._ensure_loaded",
        _fail_load,
    )

    validate_result = runner.invoke(
        app,
        ["validate", "tests/fixtures/storyboard_valid.json"],
        env=_local_env(tmp_path),
    )
    plan_result = runner.invoke(
        app,
        ["plan", "tests/fixtures/storyboard_valid.json"],
        env=_local_env(tmp_path),
    )
    assert validate_result.exit_code == 0
    assert plan_result.exit_code == 0


def test_film_command_validation_failure(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        ["film", "tests/fixtures/storyboard_invalid_missing_required.json"],
        env=_env(tmp_path),
    )
    assert result.exit_code == 1
    assert "validation" in result.stderr.lower()


def test_assemble_command_stub_not_implemented() -> None:
    result = runner.invoke(app, ["assemble"])
    assert result.exit_code == 2
    assert "Not implemented yet" in result.stderr


def test_smoke_test_command_stub_not_implemented() -> None:
    result = runner.invoke(app, ["smoke-test"])
    assert result.exit_code == 2
    assert "Not implemented yet" in result.stderr
