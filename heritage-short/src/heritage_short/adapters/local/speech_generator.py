from __future__ import annotations

from pathlib import Path
from typing import Protocol

from heritage_short.adapters.local.kokoro_english import KokoroEnglishSpeechEngine
from heritage_short.adapters.local.mms_amharic import MmsAmharicSpeechEngine
from heritage_short.ports.speech_generator import (
    NarrationSegment,
    SpeechGeneratorPort,
    SpeechRequest,
)


class LocalSpeechEngine(Protocol):
    def synthesize(self, request: SpeechRequest, output_path: Path) -> NarrationSegment:
        ...


class LocalSpeechGenerator(SpeechGeneratorPort):
    """Routes local synthesis by request language to engine-specific adapters."""

    def __init__(
        self,
        amharic_engine: LocalSpeechEngine,
        english_engine: LocalSpeechEngine,
    ) -> None:
        self.amharic_engine = amharic_engine
        self.english_engine = english_engine

    @classmethod
    def from_model_settings(
        cls,
        amharic_model_id: str,
        english_model_id: str,
        cache_dir: Path,
        device_preference: str,
        english_voice: str,
        english_lang_code: str,
    ) -> LocalSpeechGenerator:
        return cls(
            amharic_engine=MmsAmharicSpeechEngine(
                model_id=amharic_model_id,
                cache_dir=cache_dir / "mms-amharic",
                device_preference=device_preference,
            ),
            english_engine=KokoroEnglishSpeechEngine(
                model_id=english_model_id,
                cache_dir=cache_dir / "kokoro-english",
                device_preference=device_preference,
                voice=english_voice,
                lang_code=english_lang_code,
            ),
        )

    def synthesize_batch(
        self,
        requests: list[SpeechRequest],
        output_dir: Path,
    ) -> list[NarrationSegment]:
        output_dir.mkdir(parents=True, exist_ok=True)
        segments: list[NarrationSegment] = []
        for index, request in enumerate(requests, start=1):
            engine = self._select_engine(request.language)
            filename = f"{index:03d}_{request.shot_id}.wav"
            segment = engine.synthesize(request=request, output_path=output_dir / filename)
            segments.append(segment)
        return segments

    def model_for_language(self, language: str) -> str:
        """Model id used for a narration language (logged as the model of each TTS call)."""
        engine = self._select_engine(language)
        return str(getattr(engine, "model_id", type(engine).__name__))

    def _select_engine(self, language: str) -> LocalSpeechEngine:
        normalized = language.lower().strip()
        if normalized.startswith("am"):
            return self.amharic_engine
        if normalized.startswith("en"):
            return self.english_engine
        raise ValueError(
            "Unsupported narration language for local TTS provider routing: "
            f"{language!r}. Configure narration language as am-ET or en-*"
        )
