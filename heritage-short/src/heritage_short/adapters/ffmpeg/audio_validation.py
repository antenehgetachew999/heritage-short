from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from heritage_short.adapters.ffmpeg.video_validation import discover_ffmpeg

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_AUDIO_STREAM_RE = re.compile(
    r"Stream\s+#\d+:\d+(?:\[[^\]]+\])?(?:\([^)]+\))?:\s*Audio:\s*([^,\s]+)(.*)"
)
_SAMPLE_RATE_RE = re.compile(r"(\d+)\s*Hz")


@dataclass(frozen=True)
class ValidatedAudioMetadata:
    duration_sec: float
    sample_rate: int
    channels: int
    codec: str
    audio_format: str


def _discover_ffprobe(ffmpeg_bin: str) -> str | None:
    candidate = Path(ffmpeg_bin).with_name("ffprobe")
    if candidate.exists() and candidate.is_file():
        return str(candidate)
    return shutil.which("ffprobe")


def _parse_channels(stream_tail: str) -> int:
    lowered = stream_tail.lower()
    if "stereo" in lowered:
        return 2
    if "mono" in lowered:
        return 1
    ch_match = re.search(r"(\d+)\s*channels?", lowered)
    if ch_match:
        return max(1, int(ch_match.group(1)))
    return 1


def _probe_with_ffprobe(ffprobe_bin: str, audio_path: Path) -> ValidatedAudioMetadata:
    proc = subprocess.run(
        [
            ffprobe_bin,
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=codec_name,sample_rate,channels,duration",
            "-show_entries",
            "format=duration,format_name",
            "-of",
            "json",
            str(audio_path),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise ValueError(
            f"ffprobe failed for '{audio_path.name}': "
            f"exit={proc.returncode}; stderr={proc.stderr.strip()}"
        )
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError(f"ffprobe returned invalid JSON for '{audio_path.name}'") from exc

    streams = payload.get("streams")
    if not isinstance(streams, list) or not streams:
        raise ValueError(f"Audio '{audio_path.name}' contains no audio stream.")

    stream = streams[0]
    codec = str(stream.get("codec_name") or "").strip()
    try:
        sample_rate = int(stream.get("sample_rate") or 0)
        channels = int(stream.get("channels") or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Audio '{audio_path.name}' has invalid stream metadata.") from exc
    if not codec or sample_rate <= 0 or channels < 1:
        raise ValueError(f"Audio '{audio_path.name}' has invalid audio parameters: {stream}")

    raw_duration = stream.get("duration") or (payload.get("format") or {}).get("duration")
    if raw_duration is None:
        raise ValueError(f"Audio '{audio_path.name}' has missing duration.")
    try:
        duration_sec = float(raw_duration)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Audio '{audio_path.name}' has invalid duration.") from exc

    fmt = audio_path.suffix.lstrip(".").lower() or str(
        (payload.get("format") or {}).get("format_name") or codec
    )
    return ValidatedAudioMetadata(
        duration_sec=duration_sec,
        sample_rate=sample_rate,
        channels=channels,
        codec=codec,
        audio_format=fmt,
    )


def _parse_ffmpeg_stderr(stderr: str, audio_path: Path) -> ValidatedAudioMetadata:
    stream_match = _AUDIO_STREAM_RE.search(stderr)
    if stream_match is None:
        raise ValueError(f"Audio '{audio_path.name}' contains no decodable audio stream.")
    codec = stream_match.group(1).strip()
    tail = stream_match.group(2)
    sr_match = _SAMPLE_RATE_RE.search(tail)
    sample_rate = int(sr_match.group(1)) if sr_match else 0
    channels = _parse_channels(tail)
    if not codec or sample_rate <= 0 or channels < 1:
        raise ValueError(f"Audio '{audio_path.name}' has invalid audio stream metadata.")

    dur_match = _DURATION_RE.search(stderr)
    if dur_match is None:
        raise ValueError(f"Audio '{audio_path.name}' has no reported duration.")
    hours = int(dur_match.group(1))
    minutes = int(dur_match.group(2))
    seconds = float(dur_match.group(3))
    duration_sec = hours * 3600.0 + minutes * 60.0 + seconds
    fmt = audio_path.suffix.lstrip(".").lower() or codec
    return ValidatedAudioMetadata(
        duration_sec=duration_sec,
        sample_rate=sample_rate,
        channels=channels,
        codec=codec,
        audio_format=fmt,
    )


def validate_audio_file_ffmpeg(
    audio_path: Path,
    *,
    ffmpeg_bin: str | None = None,
    min_duration_sec: float = 0.05,
) -> ValidatedAudioMetadata:
    """Verify an audio file exists, is non-empty, probes cleanly, and decodes via FFmpeg."""
    if not audio_path.exists() or not audio_path.is_file():
        raise ValueError(f"Audio file is missing: {audio_path}")
    if audio_path.stat().st_size <= 0:
        raise ValueError(f"Audio file is empty: {audio_path}")

    resolved_ffmpeg = discover_ffmpeg(ffmpeg_bin)
    ffprobe_bin = _discover_ffprobe(resolved_ffmpeg)
    probed = _probe_with_ffprobe(ffprobe_bin, audio_path) if ffprobe_bin else None

    decode_proc = subprocess.run(
        [resolved_ffmpeg, "-hide_banner", "-v", "info", "-i", str(audio_path), "-f", "null", "-"],
        check=False,
        capture_output=True,
        text=True,
    )
    if decode_proc.returncode != 0:
        raise ValueError(
            f"FFmpeg decode validation failed for '{audio_path.name}': "
            f"exit={decode_proc.returncode}; stderr={decode_proc.stderr.strip()}"
        )

    metadata = probed or _parse_ffmpeg_stderr(decode_proc.stderr, audio_path)
    if metadata.duration_sec < min_duration_sec:
        raise ValueError(
            f"Audio '{audio_path.name}' duration {metadata.duration_sec:.3f}s "
            f"is below minimum {min_duration_sec:.3f}s."
        )
    return metadata


def convert_audio_to_wav(
    source_path: Path,
    wav_path: Path,
    *,
    ffmpeg_bin: str | None = None,
) -> None:
    """Transcode a validated audio file to PCM WAV while preserving the source file."""
    resolved_ffmpeg = discover_ffmpeg(ffmpeg_bin)
    wav_path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [
            resolved_ffmpeg,
            "-y",
            "-i",
            str(source_path),
            "-c:a",
            "pcm_s16le",
            str(wav_path),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise ValueError(
            f"FFmpeg WAV conversion failed for '{source_path.name}': "
            f"exit={proc.returncode}; stderr={proc.stderr.strip()}"
        )
