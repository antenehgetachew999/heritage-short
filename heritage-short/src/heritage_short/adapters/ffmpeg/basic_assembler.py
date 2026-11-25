from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import cast

from imageio_ffmpeg import get_ffmpeg_exe

from heritage_short.ports.radio_cut_assembler import (
    RadioCutAssembleRequest,
    RadioCutAssembleResult,
    RadioCutAssemblerPort,
)


class BasicFfmpegRadioCutAssembler(RadioCutAssemblerPort):
    def __init__(self, ffmpeg_bin: str | None = None) -> None:
        self.ffmpeg_bin = ffmpeg_bin or self._discover_ffmpeg()

    def assemble(self, request: RadioCutAssembleRequest) -> RadioCutAssembleResult:
        request.output_dir.mkdir(parents=True, exist_ok=True)
        request.visuals_dir.mkdir(parents=True, exist_ok=True)
        request.music_dir.mkdir(parents=True, exist_ok=True)

        if request.shot_videos:
            visual_name = "assembled_visual.mp4"
        elif request.shot_images:
            visual_name = "keyframes_visual.mp4"
        else:
            visual_name = "placeholder_visual.mp4"
        visual_path = request.visuals_dir / visual_name
        music_path = request.music_dir / "placeholder_music.wav"
        narration_concat_path = request.output_dir / "narration_combined.wav"
        narration_mix_path = request.output_dir / "narration_music_mix.wav"
        output_video_path = request.output_dir / "radio_cut.mp4"

        if request.shot_videos:
            self._create_visual_from_mixed_shots(visual_path, request.shot_videos)
        elif request.shot_images:
            self._create_visual_from_images(visual_path, request.shot_images)
        else:
            self._create_visual(visual_path, request.total_duration_sec)
        self._concat_narration(request.narration_segments, narration_concat_path)
        if request.music_track_path is not None:
            music_path = request.music_dir / "selected_music.wav"
            self._prepare_music_track(
                source_path=request.music_track_path,
                output_path=music_path,
                duration_sec=request.total_duration_sec,
                volume=request.music_volume,
                fade_in_sec=request.music_fade_in_sec,
                fade_out_sec=request.music_fade_out_sec,
            )
            self._mix_audio(
                narration_concat_path,
                music_path,
                narration_mix_path,
                music_gain=1.0,
            )
        else:
            self._create_music(music_path, request.total_duration_sec)
            self._mix_audio(narration_concat_path, music_path, narration_mix_path)
        self._assemble_video(
            visual_path,
            narration_mix_path,
            request.subtitles_path,
            output_video_path,
            request.total_duration_sec,
        )
        measured_duration_sec = self._probe_duration(output_video_path)

        return RadioCutAssembleResult(
            visual_path=visual_path,
            music_path=music_path,
            narration_mix_path=narration_mix_path,
            output_video_path=output_video_path,
            measured_duration_sec=measured_duration_sec,
            visual_paths=(
                tuple(
                    path
                    for v_path, i_path, _dur in request.shot_videos
                    if (path := v_path or i_path) is not None
                )
                if request.shot_videos
                else (
                    tuple(path for path, _dur in request.shot_images)
                    if request.shot_images
                    else ()
                )
            ),
        )

    @staticmethod
    def _discover_ffmpeg() -> str:
        system_ffmpeg = shutil.which("ffmpeg")
        if system_ffmpeg:
            return system_ffmpeg
        return cast(str, get_ffmpeg_exe())

    def _create_visual(self, output_path: Path, duration_sec: float) -> None:
        self._run(
            [
                self.ffmpeg_bin,
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"color=c=black:s=1280x720:d={duration_sec:.3f}",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                str(output_path),
            ],
            "placeholder visual generation",
        )

    def _create_visual_from_images(
        self,
        output_path: Path,
        shot_images: tuple[tuple[Path, float], ...],
    ) -> None:
        clip_paths: list[Path] = []
        for idx, (image_path, duration_sec) in enumerate(shot_images, start=1):
            if not image_path.exists():
                raise RuntimeError(f"Keyframe image does not exist: {image_path}")
            clip_path = output_path.parent / f"shot_clip_{idx:03d}.mp4"
            self._run(
                [
                    self.ffmpeg_bin,
                    "-y",
                    "-loop",
                    "1",
                    "-t",
                    f"{duration_sec:.3f}",
                    "-i",
                    str(image_path),
                    "-vf",
                    (
                        "scale=1280:720:force_original_aspect_ratio=decrease,"
                        "pad=1280:720:(ow-iw)/2:(oh-ih)/2,setsar=1"
                    ),
                    "-r",
                    "24",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    str(clip_path),
                ],
                f"keyframe clip generation ({image_path.name})",
            )
            clip_paths.append(clip_path)

        self._concat_video_clips(clip_paths, output_path, "keyframe visual concatenation")

    def _create_visual_from_mixed_shots(
        self,
        output_path: Path,
        shot_videos: tuple[tuple[Path | None, Path | None, float], ...],
    ) -> None:
        clip_paths: list[Path] = []
        scale_pad = (
            "scale=1280:720:force_original_aspect_ratio=decrease,"
            "pad=1280:720:(ow-iw)/2:(oh-ih)/2,setsar=1"
        )
        for idx, (video_path, image_path, duration_sec) in enumerate(shot_videos, start=1):
            clip_path = output_path.parent / f"mixed_clip_{idx:03d}.mp4"
            if video_path is not None and video_path.exists():
                self._run(
                    [
                        self.ffmpeg_bin,
                        "-y",
                        "-i",
                        str(video_path),
                        "-t",
                        f"{duration_sec:.3f}",
                        "-vf",
                        scale_pad,
                        "-r",
                        "24",
                        "-an",
                        "-c:v",
                        "libx264",
                        "-pix_fmt",
                        "yuv420p",
                        str(clip_path),
                    ],
                    f"video clip normalization ({video_path.name})",
                )
            elif image_path is not None and image_path.exists():
                self._run(
                    [
                        self.ffmpeg_bin,
                        "-y",
                        "-loop",
                        "1",
                        "-t",
                        f"{duration_sec:.3f}",
                        "-i",
                        str(image_path),
                        "-vf",
                        scale_pad,
                        "-r",
                        "24",
                        "-c:v",
                        "libx264",
                        "-pix_fmt",
                        "yuv420p",
                        str(clip_path),
                    ],
                    f"keyframe fallback clip ({image_path.name})",
                )
            else:
                self._run(
                    [
                        self.ffmpeg_bin,
                        "-y",
                        "-f",
                        "lavfi",
                        "-i",
                        f"color=c=black:s=1280x720:r=24:d={duration_sec:.3f}",
                        "-c:v",
                        "libx264",
                        "-pix_fmt",
                        "yuv420p",
                        str(clip_path),
                    ],
                    f"placeholder fallback clip ({idx})",
                )
            clip_paths.append(clip_path)

        self._concat_video_clips(clip_paths, output_path, "mixed visual concatenation")

    def _concat_video_clips(
        self,
        clip_paths: list[Path],
        output_path: Path,
        operation: str,
    ) -> None:
        list_file = output_path.with_suffix(".txt")
        lines = [f"file '{path.resolve().as_posix()}'" for path in clip_paths]
        list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self._run(
            [
                self.ffmpeg_bin,
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(list_file),
                "-c",
                "copy",
                str(output_path),
            ],
            operation,
        )

    def _prepare_music_track(
        self,
        *,
        source_path: Path,
        output_path: Path,
        duration_sec: float,
        volume: float,
        fade_in_sec: float,
        fade_out_sec: float,
    ) -> None:
        if not source_path.exists() or not source_path.is_file() or source_path.stat().st_size == 0:
            raise RuntimeError(f"Selected music track is missing or empty: {source_path}")
        filters: list[str] = [f"volume={volume:.3f}"]
        if fade_in_sec > 0:
            filters.append(f"afade=t=in:st=0:d={min(fade_in_sec, duration_sec):.3f}")
        if fade_out_sec > 0 and duration_sec > 0:
            fade_dur = min(fade_out_sec, duration_sec)
            fade_start = max(0.0, duration_sec - fade_dur)
            filters.append(f"afade=t=out:st={fade_start:.3f}:d={fade_dur:.3f}")
        filters.append("alimiter=limit=0.95")
        self._run(
            [
                self.ffmpeg_bin,
                "-y",
                "-stream_loop",
                "-1",
                "-i",
                str(source_path),
                "-t",
                f"{duration_sec:.3f}",
                "-af",
                ",".join(filters),
                "-ar",
                "44100",
                "-ac",
                "1",
                str(output_path),
            ],
            f"selected music preparation ({source_path.name})",
        )

    def _create_music(self, output_path: Path, duration_sec: float) -> None:
        self._run(
            [
                self.ffmpeg_bin,
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"anullsrc=r=44100:cl=mono:d={duration_sec:.3f}",
                str(output_path),
            ],
            "placeholder music generation",
        )

    def _concat_narration(self, segments: list[Path], output_path: Path) -> None:
        if not segments:
            raise RuntimeError("No narration segments provided for assembly")
        list_file = output_path.with_suffix(".txt")
        lines = [f"file '{path.resolve().as_posix()}'" for path in segments]
        list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self._run(
            [
                self.ffmpeg_bin,
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(list_file),
                "-c",
                "copy",
                str(output_path),
            ],
            "narration concatenation",
        )

    def _mix_audio(
        self,
        narration_path: Path,
        music_path: Path,
        output_path: Path,
        *,
        music_gain: float = 0.12,
    ) -> None:
        sidechain_filter = (
            "[0:a]volume=1.40[n];"
            f"[1:a]volume={music_gain:.3f}[m];"
            "[m][n]sidechaincompress=threshold=0.04:ratio=4:attack=20:release=350[ducked];"
            "[n][ducked]amix=inputs=2:duration=longest:normalize=0,"
            "loudnorm=I=-16:LRA=11:TP=-1.5[aout]"
        )
        try:
            self._run(
                [
                    self.ffmpeg_bin,
                    "-y",
                    "-i",
                    str(narration_path),
                    "-i",
                    str(music_path),
                    "-filter_complex",
                    sidechain_filter,
                    "-map",
                    "[aout]",
                    str(output_path),
                ],
                "audio sidechain mix",
            )
        except RuntimeError:
            self._run(
                [
                    self.ffmpeg_bin,
                    "-y",
                    "-i",
                    str(narration_path),
                    "-i",
                    str(music_path),
                    "-filter_complex",
                    "[0:a]volume=1.40[n];"
                    "[1:a]volume=0.10[m];"
                    "[n][m]amix=inputs=2:duration=longest:normalize=0,"
                    "loudnorm=I=-16:LRA=11:TP=-1.5[aout]",
                    "-map",
                    "[aout]",
                    str(output_path),
                ],
                "audio fallback mix",
            )

    def _assemble_video(
        self,
        visual_path: Path,
        mixed_audio_path: Path,
        subtitles_path: Path,
        output_video_path: Path,
        duration_sec: float,
    ) -> None:
        subtitles_arg = subtitles_path.resolve().as_posix().replace("'", r"\'")
        self._run(
            [
                self.ffmpeg_bin,
                "-y",
                "-i",
                str(visual_path),
                "-i",
                str(mixed_audio_path),
                "-vf",
                f"subtitles='{subtitles_arg}':force_style='FontName=Arial,FontSize=14,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=1,Shadow=0,Alignment=2,MarginV=18'",
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-ac",
                "2",
                "-ar",
                "48000",
                "-movflags",
                "+faststart",
                "-t",
                f"{duration_sec:.3f}",
                str(output_video_path),
            ],
            "radio-cut assembly",
        )

    def _probe_duration(self, path: Path) -> float:
        proc = subprocess.run(
            [self.ffmpeg_bin, "-i", str(path)],
            check=False,
            capture_output=True,
            text=True,
        )
        probe_output = proc.stderr
        match = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.?\d*)", probe_output)
        if not match:
            raise RuntimeError(f"Unable to parse media duration for {path}")
        hours = int(match.group(1))
        minutes = int(match.group(2))
        seconds = float(match.group(3))
        return (hours * 3600) + (minutes * 60) + seconds

    @staticmethod
    def _run(command: list[str], operation: str) -> None:
        proc = subprocess.run(command, check=False, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(
                "FFmpeg failed during "
                f"{operation}: exit={proc.returncode}; stderr={proc.stderr.strip()}"
            )
