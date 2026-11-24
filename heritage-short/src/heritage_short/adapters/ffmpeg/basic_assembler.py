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

        visual_path = request.visuals_dir / "placeholder_visual.mp4"
        music_path = request.music_dir / "placeholder_music.wav"
        narration_concat_path = request.output_dir / "narration_combined.wav"
        narration_mix_path = request.output_dir / "narration_music_mix.wav"
        output_video_path = request.output_dir / "radio_cut.mp4"

        self._create_visual(visual_path, request.total_duration_sec)
        self._create_music(music_path, request.total_duration_sec)
        self._concat_narration(request.narration_segments, narration_concat_path)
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

    def _mix_audio(self, narration_path: Path, music_path: Path, output_path: Path) -> None:
        sidechain_filter = (
            "[0:a]volume=1.40[n];"
            "[1:a]volume=0.12[m];"
            "[m][n]sidechaincompress=threshold=0.03:ratio=8:attack=15:release=250[ducked];"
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
                f"subtitles='{subtitles_arg}':force_style='FontName=Arial,FontSize=26,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=2,Shadow=0,Alignment=2,MarginV=36'",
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
