from pathlib import Path

from heritage_short.infrastructure.settings import Settings


def test_settings_load_from_env(monkeypatch) -> None:
    monkeypatch.setenv("HERITAGE_SHORT_RUNTIME_DIR", "custom-data")
    monkeypatch.setenv("HERITAGE_SHORT_SPEECH_PROVIDER", "local")
    settings = Settings()
    assert settings.runtime_dir == Path("custom-data")
    assert settings.speech_provider == "local"


def test_settings_local_model_defaults() -> None:
    settings = Settings()
    assert settings.local_tts_amharic_model_id == "facebook/mms-tts-amh"
    assert settings.local_tts_english_model_id == "hexgrad/Kokoro-82M"


def test_resolve_relative_path() -> None:
    settings = Settings()
    root = Path("/tmp/project")
    expected = (root / "schema/storyboard.schema.json").resolve()
    assert settings.resolve_path(Path("schema/storyboard.schema.json"), root) == expected
