from __future__ import annotations

import wave
from pathlib import Path

import pytest

from heritage_short.adapters.local.speech_generator import LocalSpeechGenerator
from heritage_short.ports.speech_generator import NarrationSegment, SpeechRequest


class _FakeEngine:
    def __init__(self, marker: str) -> None:
        self.marker = marker
        self.calls: list[str] = []

    def synthesize(self, request: SpeechRequest, output_path: Path) -> NarrationSegment:
        self.calls.append(request.shot_id)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(output_path), "wb") as wav_handle:
            wav_handle.setnchannels(1)
            wav_handle.setsampwidth(2)
            wav_handle.setframerate(16_000)
            wav_handle.writeframes(b"\x00\x00" * 16000)
        return NarrationSegment(shot_id=request.shot_id, audio_path=output_path, duration_sec=1.0)


def test_local_generator_routes_by_language_and_persists_audio(tmp_path: Path) -> None:
    am_engine = _FakeEngine("am")
    en_engine = _FakeEngine("en")
    generator = LocalSpeechGenerator(amharic_engine=am_engine, english_engine=en_engine)

    segments = generator.synthesize_batch(
        requests=[
            SpeechRequest(
                shot_id="shot_amh",
                text="ሰላም",
                language="am-ET",
                voice="default",
                style_instructions="calm",
            ),
            SpeechRequest(
                shot_id="shot_eng",
                text="hello",
                language="en-US",
                voice="default",
                style_instructions="calm",
            ),
        ],
        output_dir=tmp_path,
    )

    assert len(segments) == 2
    assert am_engine.calls == ["shot_amh"]
    assert en_engine.calls == ["shot_eng"]
    assert segments[0].audio_path.exists()
    assert segments[1].audio_path.exists()


def test_local_generator_rejects_unsupported_language(tmp_path: Path) -> None:
    generator = LocalSpeechGenerator(
        amharic_engine=_FakeEngine("am"),
        english_engine=_FakeEngine("en"),
    )
    with pytest.raises(ValueError, match="Unsupported narration language"):
        generator.synthesize_batch(
            requests=[
                SpeechRequest(
                    shot_id="shot_x",
                    text="bonjour",
                    language="fr-FR",
                    voice="default",
                    style_instructions="calm",
                )
            ],
            output_dir=tmp_path,
        )
