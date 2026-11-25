from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from heritage_short.ports.subtitle_writer import SubtitleCue

_SRT_TIME_RE = re.compile(
    r"^(\d{2}):(\d{2}):(\d{2}),(\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2}),(\d{3})$"
)


@dataclass(frozen=True)
class SubtitlePolicyConfig:
    max_cps: float = 20.0
    max_line_length: int = 42
    max_lines_per_cue: int = 2
    min_cue_duration_sec: float = 0.5
    max_cue_duration_sec: float = 12.0


@dataclass(frozen=True)
class SubtitlePolicyViolation:
    cue_index: int
    rule: str
    message: str


def _parse_srt_timestamp(h: str, m: str, s: str, ms: str) -> float:
    minutes = int(m)
    seconds = int(s)
    millis = int(ms)
    if minutes >= 60 or seconds >= 60:
        raise ValueError(f"Invalid timestamp component {h}:{m}:{s},{ms}")
    return int(h) * 3600.0 + minutes * 60.0 + seconds + millis / 1000.0


def parse_srt_cues(srt_text: str) -> list[SubtitleCue]:
    blocks = [b.strip() for b in re.split(r"\r?\n\r?\n+", srt_text.strip()) if b.strip()]
    cues: list[SubtitleCue] = []
    for block_idx, block in enumerate(blocks, start=1):
        lines = block.splitlines()
        if len(lines) < 3:
            raise ValueError(f"SRT block {block_idx} is incomplete: {block!r}")
        try:
            cue_index = int(lines[0].strip())
        except ValueError as exc:
            raise ValueError(f"SRT block {block_idx} has invalid index: {lines[0]!r}") from exc
        ts_match = _SRT_TIME_RE.match(lines[1].strip())
        if ts_match is None:
            raise ValueError(
                f"SRT cue {cue_index} has invalid timestamp line: {lines[1]!r}"
            )
        start_sec = _parse_srt_timestamp(*ts_match.groups()[:4])
        end_sec = _parse_srt_timestamp(*ts_match.groups()[4:])
        text = "\n".join(lines[2:])
        cues.append(
            SubtitleCue(
                index=cue_index,
                start_sec=start_sec,
                end_sec=end_sec,
                text=text,
            )
        )
    return cues


def lint_subtitle_cues(
    cues: Sequence[SubtitleCue],
    policy: SubtitlePolicyConfig | None = None,
) -> list[SubtitlePolicyViolation]:
    cfg = policy or SubtitlePolicyConfig()
    violations: list[SubtitlePolicyViolation] = []
    if not cues:
        violations.append(
            SubtitlePolicyViolation(
                cue_index=0,
                rule="empty_subtitles",
                message="Subtitle stream contains zero cues.",
            )
        )
        return violations

    prev_end: float | None = None
    prev_index: int | None = None
    for cue in cues:
        if prev_index is not None and cue.index <= prev_index:
            violations.append(
                SubtitlePolicyViolation(
                    cue_index=cue.index,
                    rule="non_increasing_index",
                    message=f"Cue {cue.index} is not strictly after cue {prev_index}.",
                )
            )
        prev_index = cue.index

        if (
            not math.isfinite(cue.start_sec)
            or not math.isfinite(cue.end_sec)
            or cue.start_sec < 0.0
            or cue.end_sec <= cue.start_sec
        ):
            violations.append(
                SubtitlePolicyViolation(
                    cue_index=cue.index,
                    rule="invalid_timestamps",
                    message=(
                        f"Cue {cue.index} has invalid timestamps "
                        f"({cue.start_sec:.3f}s --> {cue.end_sec:.3f}s)."
                    ),
                )
            )
            continue

        if prev_end is not None and cue.start_sec < prev_end - 1e-6:
            violations.append(
                SubtitlePolicyViolation(
                    cue_index=cue.index,
                    rule="overlapping_cues",
                    message=(
                        f"Cue {cue.index} starts at {cue.start_sec:.3f}s "
                        f"before previous cue ends at {prev_end:.3f}s."
                    ),
                )
            )
        prev_end = cue.end_sec

        duration = cue.end_sec - cue.start_sec
        if duration < cfg.min_cue_duration_sec:
            violations.append(
                SubtitlePolicyViolation(
                    cue_index=cue.index,
                    rule="min_cue_duration",
                    message=(
                        f"Cue {cue.index} duration {duration:.3f}s is below "
                        f"minimum {cfg.min_cue_duration_sec:.3f}s."
                    ),
                )
            )
        if duration > cfg.max_cue_duration_sec:
            violations.append(
                SubtitlePolicyViolation(
                    cue_index=cue.index,
                    rule="max_cue_duration",
                    message=(
                        f"Cue {cue.index} duration {duration:.3f}s exceeds "
                        f"maximum {cfg.max_cue_duration_sec:.3f}s."
                    ),
                )
            )

        text_lines = cue.text.splitlines()
        if not cue.text.strip():
            violations.append(
                SubtitlePolicyViolation(
                    cue_index=cue.index,
                    rule="empty_cue_text",
                    message=f"Cue {cue.index} text is empty.",
                )
            )
            continue

        if len(text_lines) > cfg.max_lines_per_cue:
            violations.append(
                SubtitlePolicyViolation(
                    cue_index=cue.index,
                    rule="max_lines_per_cue",
                    message=(
                        f"Cue {cue.index} has {len(text_lines)} lines "
                        f"(max {cfg.max_lines_per_cue})."
                    ),
                )
            )

        for line_no, line in enumerate(text_lines, start=1):
            if len(line) > cfg.max_line_length:
                violations.append(
                    SubtitlePolicyViolation(
                        cue_index=cue.index,
                        rule="max_line_length",
                        message=(
                            f"Cue {cue.index} line {line_no} has {len(line)} chars "
                            f"(max {cfg.max_line_length})."
                        ),
                    )
                )

        char_count = len(cue.text.replace("\n", ""))
        cps = char_count / duration
        if cps > cfg.max_cps:
            violations.append(
                SubtitlePolicyViolation(
                    cue_index=cue.index,
                    rule="max_cps",
                    message=(
                        f"Cue {cue.index} reading speed {cps:.2f} CPS exceeds "
                        f"maximum {cfg.max_cps:.2f} CPS."
                    ),
                )
            )

    return violations


def lint_srt_file(
    srt_path: Path,
    policy: SubtitlePolicyConfig | None = None,
) -> tuple[list[SubtitleCue], list[SubtitlePolicyViolation]]:
    if not srt_path.exists() or not srt_path.is_file():
        return [], [
            SubtitlePolicyViolation(
                cue_index=0,
                rule="missing_srt_file",
                message=f"Subtitle file is missing: {srt_path}",
            )
        ]
    raw_text = srt_path.read_text(encoding="utf-8")
    try:
        cues = parse_srt_cues(raw_text)
    except ValueError as exc:
        return [], [
            SubtitlePolicyViolation(
                cue_index=0,
                rule="invalid_srt_syntax",
                message=str(exc),
            )
        ]
    return cues, lint_subtitle_cues(cues, policy=policy)
