from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from heritage_short.ports.subtitle_writer import SubtitleCue, SubtitleWriterPort


class SrtSubtitleWriter(SubtitleWriterPort):
    def write(self, cues: list[SubtitleCue], path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        lines: list[str] = []
        for cue in cues:
            lines.extend(
                [
                    str(cue.index),
                    f"{self._fmt(cue.start_sec)} --> {self._fmt(cue.end_sec)}",
                    cue.text,
                    "",
                ]
            )
        path.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")
        return path

    @staticmethod
    def _fmt(seconds: float) -> str:
        td = timedelta(seconds=max(0.0, seconds))
        total_ms = int(td.total_seconds() * 1000)
        hours = total_ms // 3_600_000
        remainder = total_ms % 3_600_000
        minutes = remainder // 60_000
        remainder %= 60_000
        secs = remainder // 1000
        ms = remainder % 1000
        return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"
