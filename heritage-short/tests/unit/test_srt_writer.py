from pathlib import Path

from heritage_short.adapters.subtitles.srt_writer import SrtSubtitleWriter
from heritage_short.ports.subtitle_writer import SubtitleCue


def test_srt_writer_outputs_valid_timestamps(tmp_path: Path) -> None:
    writer = SrtSubtitleWriter()
    target = tmp_path / "subtitles" / "english.srt"
    cues = [
        SubtitleCue(index=1, start_sec=0.0, end_sec=1.5, text="line one"),
        SubtitleCue(index=2, start_sec=1.5, end_sec=3.0, text="line two"),
    ]

    output = writer.write(cues=cues, path=target)

    content = output.read_text(encoding="utf-8")
    assert "00:00:00,000 --> 00:00:01,500" in content
    assert "00:00:01,500 --> 00:00:03,000" in content
    assert "line one" in content
    assert "line two" in content
