from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class SpeechRequest:
    shot_id: str
    text: str
    language: str
    voice: str
    style_instructions: str


@dataclass(frozen=True)
class NarrationSegment:
    shot_id: str
    audio_path: Path
    duration_sec: float


class SpeechGeneratorPort(Protocol):
    def synthesize_batch(
        self,
        requests: list[SpeechRequest],
        output_dir: Path,
    ) -> list[NarrationSegment]:
        ...
