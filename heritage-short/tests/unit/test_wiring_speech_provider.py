from pathlib import Path

from heritage_short.adapters.local.speech_generator import LocalSpeechGenerator
from heritage_short.adapters.mock.speech_generator import MockSpeechGenerator
from heritage_short.bootstrap.wiring import build_services


def _set_base_env(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HERITAGE_SHORT_RUNTIME_DIR", str(tmp_path / "pipeline-data"))
    monkeypatch.setenv("HERITAGE_SHORT_RUNS_JSONL", str(tmp_path / "runs.jsonl"))
    monkeypatch.setenv(
        "HERITAGE_SHORT_SCHEMA_PATH",
        str(Path("schema/storyboard.schema.json").resolve()),
    )


def test_wiring_uses_mock_provider_by_default(monkeypatch, tmp_path: Path) -> None:
    _set_base_env(monkeypatch, tmp_path)
    monkeypatch.delenv("HERITAGE_SHORT_SPEECH_PROVIDER", raising=False)
    services = build_services(project_root=Path.cwd())
    assert isinstance(services.film_runner.speech_generator, MockSpeechGenerator)


def test_wiring_uses_local_provider_when_enabled(monkeypatch, tmp_path: Path) -> None:
    _set_base_env(monkeypatch, tmp_path)
    monkeypatch.setenv("HERITAGE_SHORT_SPEECH_PROVIDER", "local")
    monkeypatch.setenv("HERITAGE_SHORT_LOCAL_TTS_DEVICE", "cpu")
    services = build_services(project_root=Path.cwd())
    assert isinstance(services.film_runner.speech_generator, LocalSpeechGenerator)
