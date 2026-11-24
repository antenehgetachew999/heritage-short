import wave
from pathlib import Path

from heritage_short.adapters.mock.speech_generator import MockSpeechGenerator
from heritage_short.ports.speech_generator import SpeechRequest


def test_mock_speech_generator_writes_deterministic_segments(tmp_path: Path) -> None:
    generator = MockSpeechGenerator(sample_rate=16_000)
    requests = [
        SpeechRequest(
            shot_id="shot_001",
            text="hello world",
            language="en",
            voice="voice_1",
            style_instructions="clear",
        ),
        SpeechRequest(
            shot_id="shot_002",
            text="this is a longer narration sentence",
            language="en",
            voice="voice_1",
            style_instructions="clear",
        ),
    ]

    segments = generator.synthesize_batch(requests=requests, output_dir=tmp_path)

    assert len(segments) == 2
    assert segments[0].audio_path.exists()
    assert segments[1].duration_sec >= segments[0].duration_sec

    with wave.open(str(segments[0].audio_path), "rb") as wav_handle:
        assert wav_handle.getframerate() == 16_000
        assert wav_handle.getnchannels() == 1
