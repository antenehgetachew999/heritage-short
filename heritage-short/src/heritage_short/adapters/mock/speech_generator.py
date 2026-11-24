from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

from heritage_short.ports.speech_generator import (
    NarrationSegment,
    SpeechGeneratorPort,
    SpeechRequest,
)


class MockSpeechGenerator(SpeechGeneratorPort):
    """Deterministic offline speech mock that writes mono WAV tone segments."""

    def __init__(self, sample_rate: int = 24_000) -> None:
        self.sample_rate = sample_rate

    def synthesize_batch(
        self,
        requests: list[SpeechRequest],
        output_dir: Path,
    ) -> list[NarrationSegment]:
        output_dir.mkdir(parents=True, exist_ok=True)
        segments: list[NarrationSegment] = []
        for index, req in enumerate(requests, start=1):
            duration_sec = self._duration_for_text(req.text)
            filename = f"{index:03d}_{req.shot_id}.wav"
            path = output_dir / filename
            self._write_tone(
                path=path,
                duration_sec=duration_sec,
                freq_hz=self._freq_for_shot(req.shot_id),
            )
            segments.append(
                NarrationSegment(
                    shot_id=req.shot_id,
                    audio_path=path,
                    duration_sec=duration_sec,
                )
            )
        return segments

    @staticmethod
    def _duration_for_text(text: str) -> float:
        word_count = len([part for part in text.split() if part.strip()])
        return round(max(1.2, word_count * 0.36), 3)

    @staticmethod
    def _freq_for_shot(shot_id: str) -> float:
        return 190.0 + (sum(ord(ch) for ch in shot_id) % 120)

    def _write_tone(self, path: Path, duration_sec: float, freq_hz: float) -> None:
        sample_count = int(self.sample_rate * duration_sec)
        amplitude = 0.18
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "w") as wav_handle:
            wav_handle.setnchannels(1)
            wav_handle.setsampwidth(2)
            wav_handle.setframerate(self.sample_rate)
            for i in range(sample_count):
                sample = amplitude * math.sin((2.0 * math.pi * freq_hz * i) / self.sample_rate)
                wav_handle.writeframes(struct.pack("<h", int(sample * 32767.0)))
