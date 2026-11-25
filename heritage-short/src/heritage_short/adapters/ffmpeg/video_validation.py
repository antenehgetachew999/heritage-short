from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import cast

from imageio_ffmpeg import get_ffmpeg_exe

from heritage_short.ports.video_generator import ValidatedVideoMetadata

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_VIDEO_STREAM_RE = re.compile(
    r"Stream\s+#\d+:\d+(?:\[[^\]]+\])?(?:\([^)]+\))?:\s*Video:\s*([^,\s]+).*?,\s*(\d+)x(\d+)"
)
_FPS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:fps|tbr)")


def discover_ffmpeg(ffmpeg_bin: str | None = None) -> str:
    if ffmpeg_bin:
        return ffmpeg_bin
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg
    return cast(str, get_ffmpeg_exe())


def _discover_ffprobe(ffmpeg_bin: str) -> str | None:
    candidate = Path(ffmpeg_bin).with_name("ffprobe")
    if candidate.exists() and candidate.is_file():
        return str(candidate)
    return shutil.which("ffprobe")


def _parse_rate(rate_str: object) -> float | None:
    if not isinstance(rate_str, str) or "/" not in rate_str:
        return None
    num_s, den_s = rate_str.split("/", 1)
    try:
        num = float(num_s)
        den = float(den_s)
    except ValueError:
        return None
    if den <= 0:
        return None
    return round(num / den, 4)


def _probe_with_ffprobe(ffprobe_bin: str, video_path: Path) -> ValidatedVideoMetadata | None:
    proc = subprocess.run(
        [
            ffprobe_bin,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=codec_name,width,height,r_frame_rate,duration",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(video_path),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise ValueError(
            f"ffprobe failed for '{video_path.name}': "
            f"exit={proc.returncode}; stderr={proc.stderr.strip()}"
        )
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError(f"ffprobe returned invalid JSON for '{video_path.name}'") from exc

    streams = payload.get("streams")
    if not isinstance(streams, list) or not streams:
        raise ValueError(f"Video '{video_path.name}' contains no video stream.")

    stream = streams[0]
    width = int(stream.get("width") or 0)
    height = int(stream.get("height") or 0)
    codec = str(stream.get("codec_name") or "").strip()
    if width <= 0 or height <= 0 or not codec:
        raise ValueError(f"Video '{video_path.name}' has invalid stream metadata: {stream}")

    raw_duration = stream.get("duration") or (payload.get("format") or {}).get("duration")
    if raw_duration is None:
        raise ValueError(f"Video '{video_path.name}' has missing duration.")
    try:
        duration_sec = float(raw_duration)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Video '{video_path.name}' has missing or invalid duration.") from exc

    fps = _parse_rate(stream.get("r_frame_rate"))
    return ValidatedVideoMetadata(
        width=width,
        height=height,
        duration_sec=duration_sec,
        fps=fps,
        codec=codec,
    )


def _parse_ffmpeg_stderr(stderr: str, video_path: Path) -> ValidatedVideoMetadata:
    stream_match = _VIDEO_STREAM_RE.search(stderr)
    if stream_match is None:
        raise ValueError(f"Video '{video_path.name}' contains no decodable video stream.")
    codec = stream_match.group(1).strip()
    width = int(stream_match.group(2))
    height = int(stream_match.group(3))
    if width <= 0 or height <= 0 or not codec:
        raise ValueError(f"Video '{video_path.name}' has invalid video stream dimensions.")

    dur_match = _DURATION_RE.search(stderr)
    if dur_match is None:
        raise ValueError(f"Video '{video_path.name}' has no reported duration.")
    hours = int(dur_match.group(1))
    minutes = int(dur_match.group(2))
    seconds = float(dur_match.group(3))
    duration_sec = hours * 3600.0 + minutes * 60.0 + seconds

    fps_match = _FPS_RE.search(stderr[stream_match.start() :])
    fps = float(fps_match.group(1)) if fps_match else None
    return ValidatedVideoMetadata(
        width=width,
        height=height,
        duration_sec=duration_sec,
        fps=fps,
        codec=codec,
    )


def validate_video_file(
    video_path: Path,
    *,
    ffmpeg_bin: str | None = None,
    min_duration_sec: float = 0.05,
) -> ValidatedVideoMetadata:
    """Verify that a generated MP4 exists, is non-empty, probes cleanly, and decodes."""
    if not video_path.exists() or not video_path.is_file():
        raise ValueError(f"Generated video file is missing: {video_path}")
    if video_path.stat().st_size <= 0:
        raise ValueError(f"Generated video file is empty: {video_path}")

    resolved_ffmpeg = discover_ffmpeg(ffmpeg_bin)
    ffprobe_bin = _discover_ffprobe(resolved_ffmpeg)
    probed = _probe_with_ffprobe(ffprobe_bin, video_path) if ffprobe_bin else None

    decode_proc = subprocess.run(
        [resolved_ffmpeg, "-hide_banner", "-v", "info", "-i", str(video_path), "-f", "null", "-"],
        check=False,
        capture_output=True,
        text=True,
    )
    if decode_proc.returncode != 0:
        raise ValueError(
            f"FFmpeg decode validation failed for '{video_path.name}': "
            f"exit={decode_proc.returncode}; stderr={decode_proc.stderr.strip()}"
        )

    metadata = probed or _parse_ffmpeg_stderr(decode_proc.stderr, video_path)
    if metadata.duration_sec < min_duration_sec:
        raise ValueError(
            f"Generated video '{video_path.name}' duration {metadata.duration_sec:.3f}s "
            f"is below minimum {min_duration_sec:.3f}s."
        )
    return metadata
