from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Literal

from imageio_ffmpeg import get_ffmpeg_exe

from heritage_short.adapters.ffmpeg.video_validation import validate_video_file
from heritage_short.ports.video_generator import (
    VideoGenerationRequest,
    VideoGenerationResult,
    VideoGeneratorPort,
)

CameraMotion = Literal[
    "zoom_in",
    "zoom_out",
    "pan_left",
    "pan_right",
    "pan_up",
    "pan_down",
    "static",
]

SUPPORTED_CAMERA_MOTIONS: tuple[CameraMotion, ...] = (
    "zoom_in",
    "zoom_out",
    "pan_left",
    "pan_right",
    "pan_up",
    "pan_down",
    "static",
)

_DEFAULT_ROTATION: tuple[CameraMotion, ...] = (
    "zoom_in",
    "pan_right",
    "zoom_out",
    "pan_left",
)


def resolve_ffmpeg_executable(ffmpeg_bin: str | None = None) -> str:
    """Discover a working FFmpeg binary via explicit override, PATH, or imageio-ffmpeg."""
    if ffmpeg_bin is not None and ffmpeg_bin.strip():
        cleaned = ffmpeg_bin.strip()
        found = shutil.which(cleaned)
        if found:
            return found
        candidate = Path(cleaned)
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
        raise RuntimeError(
            f"Configured FFmpeg binary not found or not executable: {cleaned!r}. "
            "Install FFmpeg on PATH or update HERITAGE_SHORT_FFMPEG_BIN."
        )

    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg

    try:
        fallback = str(get_ffmpeg_exe())
    except Exception as exc:
        raise RuntimeError(
            "FFmpeg is not available on PATH and imageio-ffmpeg fallback failed. "
            "Install FFmpeg (e.g. `brew install ffmpeg` on macOS) or set HERITAGE_SHORT_FFMPEG_BIN."
        ) from exc

    if not fallback or not Path(fallback).is_file():
        raise RuntimeError(
            "FFmpeg is not available on PATH and no bundled FFmpeg executable was found. "
            "Install FFmpeg (e.g. `brew install ffmpeg` on macOS) or set HERITAGE_SHORT_FFMPEG_BIN."
        )
    return fallback


def select_camera_motion(
    *,
    motion_prompt: str | None,
    prompt: str | None,
    shot_id: str,
    seed: int | None,
    default_motion: str | None = None,
) -> CameraMotion:
    """Deterministically select a supported camera motion from shot metadata."""
    normalized_default = (
        default_motion.strip().lower()
        if default_motion is not None and default_motion.strip()
        else None
    )
    if normalized_default is not None and normalized_default not in SUPPORTED_CAMERA_MOTIONS:
        raise ValueError(
            f"Unsupported camera motion {default_motion!r}; "
            f"expected one of {SUPPORTED_CAMERA_MOTIONS}."
        )

    text = " ".join(part for part in (motion_prompt, prompt) if part).lower()
    keyword_rules: tuple[tuple[tuple[str, ...], CameraMotion], ...] = (
        (("zoom out", "zoom-out", "pull back", "pull out", "widen"), "zoom_out"),
        (("zoom in", "zoom-in", "push in", "dolly in", "closer"), "zoom_in"),
        (("pan left", "pan-left", "move left", "sweep left", "truck left"), "pan_left"),
        (("pan right", "pan-right", "move right", "sweep right", "truck right"), "pan_right"),
        (("pan up", "pan-up", "tilt up", "rise up", "crane up"), "pan_up"),
        (("pan down", "pan-down", "tilt down", "lower down", "crane down"), "pan_down"),
        (("static", "still camera", "locked off", "lock-off", "hold steady"), "static"),
    )
    for keywords, motion in keyword_rules:
        if any(kw in text for kw in keywords):
            return motion

    if normalized_default is not None:
        return normalized_default  # type: ignore[return-value]

    digest = hashlib.sha256(f"{shot_id}:{seed if seed is not None else 0}".encode()).digest()
    return _DEFAULT_ROTATION[digest[0] % len(_DEFAULT_ROTATION)]


def build_cinematic_filter_chain(
    *,
    width: int,
    height: int,
    fps_int: int,
    frame_count: int,
    duration_sec: float,
    motion: CameraMotion,
    fade_duration_sec: float = 0.0,
) -> str:
    """Build an FFmpeg filter graph preserving aspect ratio without black borders."""
    denom = max(1, frame_count - 1)
    eased_t = f"(0.5*(1-cos(PI*min(1,on/{denom}))))"

    # Supersample before zoompan so integer-pixel crop steps become subpixel-smooth.
    scale_factor = 4 if max(width, height) * 4 <= 3840 else 2
    work_w = width * scale_factor
    work_h = height * scale_factor
    prep = (
        f"scale={work_w}:{work_h}:force_original_aspect_ratio=increase:flags=lanczos,"
        f"crop={work_w}:{work_h}:(iw-{work_w})/2:(ih-{work_h})/2,"
        "setsar=1"
    )

    if motion == "zoom_in":
        z_expr = f"1.0+0.15*{eased_t}"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"
    elif motion == "zoom_out":
        z_expr = f"1.15-0.15*{eased_t}"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"
    elif motion == "pan_left":
        z_expr = "1.12"
        x_expr = f"(iw-iw/zoom)*(1-{eased_t})"
        y_expr = "ih/2-(ih/zoom/2)"
    elif motion == "pan_right":
        z_expr = "1.12"
        x_expr = f"(iw-iw/zoom)*{eased_t}"
        y_expr = "ih/2-(ih/zoom/2)"
    elif motion == "pan_up":
        z_expr = "1.12"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = f"(ih-ih/zoom)*(1-{eased_t})"
    elif motion == "pan_down":
        z_expr = "1.12"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = f"(ih-ih/zoom)*{eased_t}"
    else:  # static
        z_expr = "1.0"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"

    filters = [
        prep,
        (
            f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}'"
            f":d={frame_count}:s={width}x{height}:fps={fps_int}"
        ),
    ]

    if fade_duration_sec > 0.0 and duration_sec > fade_duration_sec * 2.0:
        fade_out_start = max(0.0, duration_sec - fade_duration_sec)
        filters.append(f"fade=t=in:st=0:d={fade_duration_sec:.3f}")
        filters.append(f"fade=t=out:st={fade_out_start:.3f}:d={fade_duration_sec:.3f}")

    return ",".join(filters)


class LocalCinematicVideoGenerator(VideoGeneratorPort):
    """CPU-only FFmpeg cinematic 2D motion generator from still keyframe images."""

    def __init__(
        self,
        *,
        ffmpeg_bin: str | None = None,
        preset: str = "medium",
        fade_duration_sec: float = 0.0,
        default_camera_motion: str | None = None,
        cancel_event: threading.Event | None = None,
    ) -> None:
        if fade_duration_sec < 0.0:
            raise ValueError("fade_duration_sec must be >= 0.0")
        self.ffmpeg_bin = ffmpeg_bin
        self.preset = preset
        self.fade_duration_sec = fade_duration_sec
        self.default_camera_motion = default_camera_motion
        self.cancel_event = cancel_event

    def generate_video(self, request: VideoGenerationRequest) -> VideoGenerationResult:
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise RuntimeError(f"Video generation cancelled for shot '{request.shot_id}'.")
        if (
            request.keyframe_image is None
            or not request.keyframe_image.exists()
            or not request.keyframe_image.is_file()
        ):
            raise RuntimeError(f"Keyframe image file is missing: {request.keyframe_image}")
        if request.keyframe_image.stat().st_size == 0:
            raise RuntimeError(f"Keyframe image file is empty: {request.keyframe_image}")
        if request.duration_sec <= 0:
            raise ValueError("Video duration_sec must be positive")
        if request.fps <= 0:
            raise ValueError("Video fps must be positive")
        if request.width < 16 or request.height < 16:
            raise ValueError("Video dimensions must be >= 16x16")
        if request.width % 2 != 0 or request.height % 2 != 0:
            raise ValueError("Video width and height must be even integers for yuv420p.")

        ffmpeg_bin = resolve_ffmpeg_executable(self.ffmpeg_bin)
        motion = select_camera_motion(
            motion_prompt=request.motion_prompt,
            prompt=request.prompt,
            shot_id=request.shot_id,
            seed=request.seed,
            default_motion=self.default_camera_motion,
        )

        fps_int = max(1, round(request.fps))
        frame_count = max(1, round(request.duration_sec * fps_int))
        filter_chain = build_cinematic_filter_chain(
            width=request.width,
            height=request.height,
            fps_int=fps_int,
            frame_count=frame_count,
            duration_sec=request.duration_sec,
            motion=motion,
            fade_duration_sec=self.fade_duration_sec,
        )

        output_path = request.output_path
        output_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = output_path.with_name(f".{output_path.name}.tmp.mp4")
        started = time.monotonic()

        cmd = [
            ffmpeg_bin,
            "-y",
            "-i",
            str(request.keyframe_image),
            "-vf",
            filter_chain,
            "-t",
            f"{request.duration_sec:.3f}",
            "-c:v",
            "libx264",
            "-preset",
            self.preset,
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(fps_int),
            str(temp_path),
        ]

        proc: subprocess.Popen[str] | None = None
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            while proc.poll() is None:
                if self.cancel_event is not None and self.cancel_event.is_set():
                    proc.terminate()
                    try:
                        proc.wait(timeout=3.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=3.0)
                    raise RuntimeError(
                        f"Video generation cancelled for shot '{request.shot_id}'."
                    )
                time.sleep(0.05)

            _stdout, stderr = proc.communicate()
            if proc.returncode != 0:
                raise RuntimeError(
                    f"FFmpeg failed during cinematic clip for {request.keyframe_image.name}: "
                    f"exit={proc.returncode}; stderr={stderr.strip()}"
                )
            if not temp_path.exists() or temp_path.stat().st_size == 0:
                raise RuntimeError(f"FFmpeg produced an empty video file: {temp_path}")

            os.replace(temp_path, output_path)
        finally:
            if proc is not None and proc.poll() is None:
                proc.kill()
            if temp_path.exists():
                temp_path.unlink(missing_ok=True)

        validated = validate_video_file(output_path, ffmpeg_bin=ffmpeg_bin)
        latency_ms = max(1, int((time.monotonic() - started) * 1000))

        return VideoGenerationResult(
            shot_id=request.shot_id,
            video_path=output_path,
            width=validated.width,
            height=validated.height,
            seed=request.seed,
            provider="local-ffmpeg",
            model="ffmpeg-cinematic-v1",
            revision="offline",
            device="cpu",
            latency_ms=latency_ms,
            parameters={
                "camera_motion": motion,
                "motion_prompt": request.motion_prompt,
                "fps": fps_int,
                "frame_count": frame_count,
                "requested_duration_sec": request.duration_sec,
                "actual_duration_sec": validated.duration_sec,
                "fade_duration_sec": self.fade_duration_sec,
                "codec": validated.codec,
            },
            cost_basis="local-cpu-free",
            limitations=("cinematic_2d_motion_not_ai_video",),
            fps=validated.fps if validated.fps is not None else float(fps_int),
            duration_sec=validated.duration_sec,
        )

    def release(self) -> None:
        return None
