from __future__ import annotations

from pathlib import Path

import pytest

from heritage_short.adapters.local.kokoro_english import (
    KokoroEnglishSpeechEngine,
    LocalTtsDependencyError,
    LocalTtsModelLoadError,
)
from heritage_short.adapters.local.mms_amharic import MmsAmharicSpeechEngine


def test_mms_dependency_error(monkeypatch) -> None:
    def _fail() -> tuple[object, object, object]:
        raise LocalTtsDependencyError("missing")

    monkeypatch.setattr("heritage_short.adapters.local.mms_amharic._import_mms_dependencies", _fail)
    engine = MmsAmharicSpeechEngine(
        model_id="facebook/mms-tts-amh",
        cache_dir=Path("/tmp/unused"),
        device_preference="cpu",
    )
    with pytest.raises(LocalTtsDependencyError):
        engine._ensure_loaded()


def test_kokoro_model_load_error(monkeypatch) -> None:
    class _NumpyStub:
        pass

    class _PipelineStub:
        def __init__(self, **_: object) -> None:
            raise RuntimeError("load failed")

    monkeypatch.setattr(
        "heritage_short.adapters.local.kokoro_english._import_kokoro_dependencies",
        lambda: (_NumpyStub, _PipelineStub),
    )
    engine = KokoroEnglishSpeechEngine(
        model_id="hexgrad/Kokoro-82M",
        cache_dir=Path("/tmp/unused"),
        voice="af_heart",
        lang_code="a",
    )
    with pytest.raises(LocalTtsModelLoadError):
        engine._ensure_loaded()


def test_mms_auto_falls_back_to_cpu_when_mps_move_fails(monkeypatch) -> None:
    class _TorchStub:
        class _Device:
            def __init__(self, name: str) -> None:
                self.name = name

            def __str__(self) -> str:
                return self.name

        class backends:
            class mps:
                @staticmethod
                def is_available() -> bool:
                    return True

        @staticmethod
        def device(name: str) -> _TorchStub._Device:
            return _TorchStub._Device(name)

    class _TokenizerFactory:
        @staticmethod
        def from_pretrained(*_args, **_kwargs) -> object:
            return object()

    class _Model:
        def __init__(self) -> None:
            self.placed_on: str | None = None

        def to(self, device) -> _Model:
            if str(device) == "mps":
                raise RuntimeError("mps unsupported")
            self.placed_on = str(device)
            return self

        def eval(self) -> None:
            return None

    model = _Model()

    class _ModelFactory:
        @staticmethod
        def from_pretrained(*_args, **_kwargs) -> _Model:
            return model

    monkeypatch.setattr(
        "heritage_short.adapters.local.mms_amharic._import_mms_dependencies",
        lambda: (_TorchStub, _TokenizerFactory, _ModelFactory),
    )

    engine = MmsAmharicSpeechEngine(
        model_id="facebook/mms-tts-amh",
        cache_dir=Path("/tmp/unused"),
        device_preference="auto",
    )
    engine._ensure_loaded()
    assert model.placed_on == "cpu"


def test_kokoro_auto_falls_back_to_cpu_when_mps_not_supported(monkeypatch) -> None:
    class _NumpyStub:
        pass

    class _TorchStub:
        class backends:
            class mps:
                @staticmethod
                def is_available() -> bool:
                    return True

    class _PipelineStub:
        def __init__(self, **kwargs: object) -> None:
            if kwargs.get("device") == "mps":
                raise RuntimeError("mps unsupported")
            self.device = kwargs.get("device", "cpu")

        def __call__(self, *_args, **_kwargs):
            return []

    monkeypatch.setattr(
        "heritage_short.adapters.local.kokoro_english._import_kokoro_dependencies",
        lambda: (_NumpyStub, _PipelineStub),
    )
    monkeypatch.setattr(
        "heritage_short.adapters.local.kokoro_english.KokoroEnglishSpeechEngine._import_torch_optional",
        staticmethod(lambda: _TorchStub),
    )

    engine = KokoroEnglishSpeechEngine(
        model_id="hexgrad/Kokoro-82M",
        cache_dir=Path("/tmp/unused"),
        device_preference="auto",
        voice="af_heart",
        lang_code="a",
    )
    pipeline = engine._ensure_loaded()
    assert pipeline.device == "cpu"
