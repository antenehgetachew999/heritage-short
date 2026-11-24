from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any

from heritage_short.adapters.local.audio_utils import write_wav_pcm16_mono
from heritage_short.adapters.local.mms_amharic import (
    LocalTtsDependencyError,
    LocalTtsInferenceError,
    LocalTtsModelLoadError,
)
from heritage_short.ports.speech_generator import NarrationSegment, SpeechRequest


def _import_kokoro_dependencies() -> tuple[Any, Any]:
    try:
        import numpy
        from kokoro import KPipeline

        return numpy, KPipeline
    except ImportError as exc:
        raise LocalTtsDependencyError(
            "Missing local TTS dependencies. Install with: pip install -e '.[local-tts]' "
            "and ensure espeak-ng is installed on macOS."
        ) from exc


class KokoroEnglishSpeechEngine:
    """Local English synthesis via HF model hexgrad/Kokoro-82M."""

    def __init__(
        self,
        model_id: str,
        cache_dir: Path,
        device_preference: str = "auto",
        voice: str = "af_heart",
        lang_code: str = "a",
    ) -> None:
        self.model_id = model_id
        self.cache_dir = cache_dir
        self.device_preference = device_preference
        self.voice = voice
        self.lang_code = lang_code
        self._pipeline: Any | None = None
        self._runtime_device = "cpu"
        self._sample_rate = 24_000

    def synthesize(self, request: SpeechRequest, output_path: Path) -> NarrationSegment:
        synth = self._ensure_loaded()
        try:
            chunks = synth(request.text, voice=self.voice)
            samples: list[float] = []
            for _graphemes, _phonemes, audio in chunks:
                if hasattr(audio, "tolist"):
                    samples.extend(audio.tolist())
                else:
                    samples.extend(float(item) for item in audio)
            if not samples:
                raise ValueError("empty kokoro waveform")
        except Exception as exc:
            raise LocalTtsInferenceError(
                "English local TTS inference failed for a narration segment"
            ) from exc

        duration_sec = write_wav_pcm16_mono(
            path=output_path,
            samples=samples,
            sample_rate=self._sample_rate,
        )
        return NarrationSegment(
            shot_id=request.shot_id,
            audio_path=output_path,
            duration_sec=round(duration_sec, 3),
        )

    def _ensure_loaded(self) -> Any:
        if self._pipeline is not None:
            return self._pipeline

        _numpy, pipeline_cls = _import_kokoro_dependencies()
        torch = self._import_torch_optional()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        preferred_device = self._resolve_device_name(torch)

        try:
            self._pipeline = self._build_pipeline(pipeline_cls, preferred_device)
            self._runtime_device = preferred_device
        except Exception as exc:
            if preferred_device == "mps" and self.device_preference.lower().strip() == "auto":
                try:
                    self._pipeline = self._build_pipeline(pipeline_cls, "cpu")
                    self._runtime_device = "cpu"
                    return self._pipeline
                except Exception as fallback_exc:
                    raise LocalTtsModelLoadError(
                        f"Unable to load English model '{self.model_id}'."
                    ) from fallback_exc
            raise LocalTtsModelLoadError(
                f"Unable to load English model '{self.model_id}'."
            ) from exc

        return self._pipeline

    def _build_pipeline(self, pipeline_cls: Any, device_name: str) -> Any:
        kwargs: dict[str, Any] = {"lang_code": self.lang_code}
        if self._accepts_kwarg(pipeline_cls, "repo_id"):
            kwargs["repo_id"] = self.model_id
        if self._accepts_kwarg(pipeline_cls, "cache_dir"):
            kwargs["cache_dir"] = str(self.cache_dir)
        if self._accepts_kwarg(pipeline_cls, "device"):
            kwargs["device"] = device_name

        try:
            return pipeline_cls(**kwargs)
        except TypeError:
            return pipeline_cls(lang_code=self.lang_code)

    @staticmethod
    def _accepts_kwarg(callable_obj: Any, kwarg: str) -> bool:
        try:
            signature = inspect.signature(callable_obj)
        except (TypeError, ValueError):
            return False
        if kwarg in signature.parameters:
            return True
        return any(
            parameter.kind == inspect.Parameter.VAR_KEYWORD
            for parameter in signature.parameters.values()
        )

    def _resolve_device_name(self, torch: Any | None) -> str:
        preference = self.device_preference.lower().strip()
        if preference == "cpu":
            return "cpu"
        if preference == "mps":
            if self._mps_available(torch):
                return "mps"
            return "cpu"
        if preference == "auto":
            if self._mps_available(torch):
                return "mps"
            return "cpu"
        return "cpu"

    @staticmethod
    def _mps_available(torch: Any | None) -> bool:
        if torch is None:
            return False
        backend = getattr(torch, "backends", None)
        mps = getattr(backend, "mps", None)
        if mps is None:
            return False
        return bool(mps.is_available())

    @staticmethod
    def _import_torch_optional() -> Any | None:
        try:
            import torch

            return torch
        except ImportError:
            return None
