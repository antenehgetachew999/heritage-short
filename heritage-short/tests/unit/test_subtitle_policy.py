from __future__ import annotations

from pathlib import Path

import pytest

from heritage_short.domain.subtitles import (
    SubtitlePolicyConfig,
    lint_srt_file,
    lint_subtitle_cues,
)
from heritage_short.ports.subtitle_writer import SubtitleCue


def test_subtitle_policy_valid_cues_and_srt(tmp_path: Path) -> None:
    cues = [
        SubtitleCue(index=1, start_sec=0.0, end_sec=2.5, text="First line here."),
        SubtitleCue(index=2, start_sec=2.5, end_sec=5.5, text="Line one\nLine two"),
    ]
    assert lint_subtitle_cues(cues) == []

    srt = tmp_path / "valid.srt"
    srt.write_text(
        "1\n00:00:00,000 --> 00:00:02,500\nFirst line here.\n\n"
        "2\n00:00:02,500 --> 00:00:05,500\nLine one\nLine two\n",
        encoding="utf-8",
    )
    parsed, violations = lint_srt_file(srt)
    assert len(parsed) == 2
    assert violations == []


@pytest.mark.parametrize(
    ("cues", "expected_rule"),
    [
        (
            [SubtitleCue(index=1, start_sec=0.0, end_sec=1.0, text="x" * 25)],
            "max_cps",
        ),
        (
            [SubtitleCue(index=1, start_sec=0.0, end_sec=5.0, text="a" * 43)],
            "max_line_length",
        ),
        (
            [SubtitleCue(index=1, start_sec=0.0, end_sec=4.0, text="a\nb\nc")],
            "max_lines_per_cue",
        ),
        (
            [SubtitleCue(index=1, start_sec=0.0, end_sec=0.3, text="hi")],
            "min_cue_duration",
        ),
        (
            [SubtitleCue(index=1, start_sec=0.0, end_sec=13.0, text="hello world")],
            "max_cue_duration",
        ),
        (
            [
                SubtitleCue(index=1, start_sec=0.0, end_sec=3.0, text="one"),
                SubtitleCue(index=2, start_sec=2.5, end_sec=5.0, text="two"),
            ],
            "overlapping_cues",
        ),
        (
            [SubtitleCue(index=1, start_sec=3.0, end_sec=2.0, text="bad")],
            "invalid_timestamps",
        ),
        (
            [SubtitleCue(index=1, start_sec=-1.0, end_sec=2.0, text="neg")],
            "invalid_timestamps",
        ),
    ],
)
def test_subtitle_policy_detects_each_violation_with_cue_index(
    cues: list[SubtitleCue],
    expected_rule: str,
) -> None:
    violations = lint_subtitle_cues(cues, policy=SubtitlePolicyConfig())
    assert any(v.rule == expected_rule for v in violations)


def test_lint_srt_file_rejects_malformed_timestamps(tmp_path: Path) -> None:
    bad_srt = tmp_path / "bad.srt"
    bad_srt.write_text("1\n00:99:00,000 --> 00:00:02,000\nInvalid\n", encoding="utf-8")
    _cues, violations = lint_srt_file(bad_srt)
    assert len(violations) == 1
    assert violations[0].rule == "invalid_srt_syntax"
