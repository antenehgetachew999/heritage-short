from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import cast

from imageio_ffmpeg import get_ffmpeg_exe

from heritage_short.ports.video_generator import (
    VideoGenerationRequest,
    VideoGenerationResult,
    VideoGeneratorPort,
)


def _discover_ffmpeg() -> str:
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg
    return cast(str, get_ffmpeg_exe())


def _run_ffmpeg(ffmpeg_bin: str, args: list[str], operation: str) -> None:
    proc = subprocess.run([ffmpeg_bin, *args], check=False, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(
            f"FFmpeg failed during {operation}: "
            f"exit={proc.returncode}; stderr={proc.stderr.strip()}"
        )


def _create_ken_burns_clip(
    ffmpeg_bin: str,
    ref_image: Path,
    output_path: Path,
    duration_sec: float,
    width: int,
    height: int,
    fps: float,
) -> None:
    """Create a deterministic Ken Burns zoom/pan MP4 clip from a still keyframe image."""
    fps_int = max(1, round(fps))
    frame_count = max(1, round(duration_sec * fps_int))
    filter_chain = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
        "setsar=1,"
        f"zoompan=z='min(zoom+0.0015,1.15)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        f":d={frame_count}:s={width}x{height}:fps={fps_int}"
    )

    _run_ffmpeg(
        ffmpeg_bin,
        [
            "-y",
            "-i",
            str(ref_image),
            "-vf",
            filter_chain,
            "-t",
            f"{duration_sec:.3f}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(fps_int),
            str(output_path),
        ],
        operation=f"ken-burns clip for {ref_image.name}",
    )


class MockVideoGenerator(VideoGeneratorPort):
    """Deterministic offline video generator writing MP4 clips via FFmpeg Ken Burns.

    Note: This is deterministic still-image animation, NOT AI image-to-video generation.
    ``motion_prompt`` is carried in metadata/parameters for interface compatibility.
    """

    def __init__(self, ffmpeg_bin: str | None = None) -> None:
        self.ffmpeg_bin = ffmpeg_bin

    def generate_video(self, request: VideoGenerationRequest) -> VideoGenerationResult:
        if (
            request.keyframe_image is None
            or not request.keyframe_image.exists()
            or not request.keyframe_image.is_file()
        ):
            raise RuntimeError(f"Keyframe image file is missing: {request.keyframe_image}")
        if request.duration_sec <= 0:
            raise ValueError("Video duration_sec must be positive")
        if request.fps <= 0:
            raise ValueError("Video fps must be positive")
        if request.width < 16 or request.height < 16:
            raise ValueError("Video dimensions must be >= 16x16")

        output_path = request.output_path
        output_path.parent.mkdir(parents=True, exist_ok=True)
        ffmpeg_bin = self.ffmpeg_bin or _discover_ffmpeg()

        _create_ken_burns_clip(
            ffmpeg_bin=ffmpeg_bin,
            ref_image=request.keyframe_image,
            output_path=output_path,
            duration_sec=request.duration_sec,
            width=request.width,
            height=request.height,
            fps=request.fps,
        )

        if not output_path.exists() or output_path.stat().st_size == 0:
            raise RuntimeError(f"FFmpeg produced an empty video file: {output_path}")

        limitations: tuple[str, ...] = ("ken_burns_deterministic_animation_not_ai_video",)

        return VideoGenerationResult(
            shot_id=request.shot_id,
            video_path=output_path,
            width=request.width,
            height=request.height,
            seed=request.seed,
            provider="mock",
            model="ffmpeg-ken-burns-v1",
            revision="offline",
            device="cpu",
            latency_ms=0,
            parameters={
                "num_inference_steps": request.num_inference_steps,
                "guidance_scale": request.guidance_scale,
                "draft_mode": request.draft_mode,
                "duration_sec": request.duration_sec,
                "fps": request.fps,
                "motion_prompt": request.motion_prompt,
            },
            cost_basis="not-applicable",
            limitations=limitations,
            fps=request.fps,
            duration_sec=request.duration_sec,
        )

    def release(self) -> None:
        return None
