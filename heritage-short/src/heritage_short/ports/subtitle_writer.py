from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class SubtitleCue:
    index: int
    start_sec: float
    end_sec: float
    text: str


class SubtitleWriterPort(Protocol):
    def write(self, cues: list[SubtitleCue], path: Path) -> Path:
        ...
