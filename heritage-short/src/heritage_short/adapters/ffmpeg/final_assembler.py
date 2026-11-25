from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
from pathlib import Path
from typing import Literal

from heritage_short.adapters.ffmpeg.audio_validation import validate_audio_file_ffmpeg
from heritage_short.adapters.ffmpeg.basic_assembler import BasicFfmpegRadioCutAssembler
from heritage_short.adapters.ffmpeg.video_validation import validate_video_file
from heritage_short.ports.final_exporter import (
    FinalExportArtifact,
    FinalExporterPort,
    FinalExportFormatSpec,
    FinalExportRequest,
    FinalExportResult,
    LoudnessReport,
)

_LOUDNORM_JSON_RE = re.compile(r"\{[^{}]*\"input_i\"[^{}]*\}", re.DOTALL)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_loudnorm_stats(stderr: str) -> dict[str, float]:
    matches = _LOUDNORM_JSON_RE.findall(stderr)
    if not matches:
        raise RuntimeError(f"Unable to parse FFmpeg loudnorm JSON output: {stderr.strip()}")
    raw = json.loads(matches[-1])
    parsed: dict[str, float] = {}
    for key in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset"):
        try:
            val = float(raw[key])
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError(f"Missing or non-numeric loudnorm field '{key}': {raw}") from exc
        if not math.isfinite(val):
            raise RuntimeError(
                f"Audio loudness measurement '{key}' is non-finite ({val}); "
                "input audio may be silent or corrupt."
            )
        parsed[key] = val
    return parsed


def _build_subtitle_style(fmt: FinalExportFormatSpec) -> tuple[str, int, int, int]:
    # FFmpeg's subtitles filter converts SRT to ASS with default PlayResX=384, PlayResY=288.
    if fmt.aspect_ratio == "9:16":
        font_size = 9
        margin_v = 35
        margin_h = 31
    else:
        font_size = 12
        margin_v = 17
        margin_h = 23
    style = (
        f"FontName=Arial,FontSize={font_size},"
        "PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
        "BorderStyle=1,Outline=1,Shadow=0,Alignment=2,"
        f"MarginV={margin_v},MarginL={margin_h},MarginR={margin_h}"
    )
    return style, font_size, margin_v, margin_h


def _write_end_card_ass(
    ass_path: Path,
    *,
    width: int,
    height: int,
    text: str,
    duration_sec: float,
) -> None:
    font_size = max(22, round(min(width, height) * 0.042))
    margin_h = max(40, round(width * 0.10))
    end_cs = round(duration_sec * 100)
    hours, rem = divmod(end_cs, 360000)
    mins, rem = divmod(rem, 6000)
    secs, cs = divmod(rem, 100)
    end_ts = f"{hours}:{mins:02d}:{secs:02d}.{cs:02d}"
    safe_text = text.replace("\n", r"\N").replace("{", "(").replace("}", ")")
    content = "\n".join(
        [
            "[Script Info]",
            "ScriptType: v4.00+",
            f"PlayResX: {width}",
            f"PlayResY: {height}",
            "",
            "[V4+ Styles]",
            (
                "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
                "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
                "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
                "Alignment, MarginL, MarginR, MarginV, Encoding"
            ),
            (
                f"Style: EndCard,Arial,{font_size},&H00F5F0E6,&H00F5F0E6,"
                f"&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,1,0,5,"
                f"{margin_h},{margin_h},20,1"
            ),
            "",
            "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
            f"Dialogue: 0,0:00:00.00,{end_ts},EndCard,,0,0,0,,{safe_text}",
            "",
        ]
    )
    ass_path.write_text(content, encoding="utf-8")


class FfmpegFinalExporter(FinalExporterPort):
    """Phase 3 FFmpeg final exporter with 2-pass loudness mastering, dual aspect, and end card."""

    def __init__(self, ffmpeg_bin: str | None = None) -> None:
        self.base = BasicFfmpegRadioCutAssembler(ffmpeg_bin=ffmpeg_bin)
        self.ffmpeg_bin = self.base.ffmpeg_bin

    def export_final(self, request: FinalExportRequest) -> FinalExportResult:
        request.output_dir.mkdir(parents=True, exist_ok=True)
        request.visuals_dir.mkdir(parents=True, exist_ok=True)
        request.music_dir.mkdir(parents=True, exist_ok=True)

        if not request.formats:
            raise RuntimeError("At least one output format must be configured for final export.")

        if request.shot_videos:
            visual_source_path = request.visuals_dir / "assembled_visual.mp4"
            self.base._create_visual_from_mixed_shots(visual_source_path, request.shot_videos)
        elif request.shot_images:
            visual_source_path = request.visuals_dir / "keyframes_visual.mp4"
            self.base._create_visual_from_images(visual_source_path, request.shot_images)
        else:
            visual_source_path = request.visuals_dir / "placeholder_visual.mp4"
            self.base._create_visual(visual_source_path, request.total_duration_sec)

        narration_concat_path = request.output_dir / "narration_combined.wav"
        narration_mix_path = request.output_dir / "narration_music_mix.wav"
        mastered_audio_path = request.output_dir / "narration_music_mastered.wav"
        self.base._concat_narration(request.narration_segments, narration_concat_path)

        if request.music_track_path is not None:
            music_path = request.music_dir / "selected_music.wav"
            self.base._prepare_music_track(
                source_path=request.music_track_path,
                output_path=music_path,
                duration_sec=request.total_duration_sec,
                volume=request.music_volume,
                fade_in_sec=request.music_fade_in_sec,
                fade_out_sec=request.music_fade_out_sec,
            )
            self.base._mix_audio(
                narration_concat_path,
                music_path,
                narration_mix_path,
                music_gain=1.0,
            )
        else:
            music_path = request.music_dir / "placeholder_music.wav"
            self.base._create_music(music_path, request.total_duration_sec)
            self.base._mix_audio(narration_concat_path, music_path, narration_mix_path)

        loudness = self._master_and_validate_audio(
            source_mix_path=narration_mix_path,
            mastered_path=mastered_audio_path,
            target_lufs=request.audio_target_lufs,
            max_true_peak_dbtp=request.audio_max_true_peak_dbtp,
            tolerance_lu=request.audio_loudness_tolerance_lu,
        )

        exports: list[FinalExportArtifact] = []
        for fmt in request.formats:
            artifact = self._export_format(
                fmt=fmt,
                visual_source_path=visual_source_path,
                mastered_audio_path=mastered_audio_path,
                subtitles_path=request.subtitles_path,
                output_dir=request.output_dir,
                duration_sec=request.total_duration_sec,
                framing_mode=request.framing_mode,
                end_card_text=request.end_card_text,
                end_card_duration_sec=request.end_card_duration_sec,
            )
            exports.append(artifact)

        return FinalExportResult(
            exports=tuple(exports),
            loudness=loudness,
            mastered_audio_path=mastered_audio_path,
            visual_source_path=visual_source_path,
            ffmpeg_version=self._probe_ffmpeg_version(),
        )

    def _master_and_validate_audio(
        self,
        *,
        source_mix_path: Path,
        mastered_path: Path,
        target_lufs: float,
        max_true_peak_dbtp: float,
        tolerance_lu: float,
    ) -> LoudnessReport:
        pass1 = self._run_capture(
            [
                self.ffmpeg_bin,
                "-y",
                "-i",
                str(source_mix_path),
                "-af",
                f"loudnorm=I={target_lufs:.2f}:TP={max_true_peak_dbtp:.2f}:LRA=11:print_format=json",
                "-f",
                "null",
                "-",
            ],
            "audio loudness measurement (pass 1)",
        )
        stats1 = _parse_loudnorm_stats(pass1.stderr)
        linear_limit = min(0.99, 10.0 ** ((max_true_peak_dbtp - 0.05) / 20.0))
        master_filter = (
            f"loudnorm=I={target_lufs:.2f}:TP={max_true_peak_dbtp:.2f}:LRA=11:"
            f"measured_I={stats1['input_i']:.2f}:measured_TP={stats1['input_tp']:.2f}:"
            f"measured_LRA={stats1['input_lra']:.2f}:measured_thresh={stats1['input_thresh']:.2f}:"
            f"offset={stats1['target_offset']:.2f}:linear=true:print_format=json,"
            f"alimiter=limit={linear_limit:.4f}:attack=5:release=50"
        )
        self._run_capture(
            [
                self.ffmpeg_bin,
                "-y",
                "-i",
                str(source_mix_path),
                "-af",
                master_filter,
                "-ar",
                "48000",
                "-ac",
                "2",
                str(mastered_path),
            ],
            "audio loudness mastering (pass 2)",
        )

        verify_proc = self._run_capture(
            [
                self.ffmpeg_bin,
                "-y",
                "-i",
                str(mastered_path),
                "-af",
                f"loudnorm=I={target_lufs:.2f}:TP={max_true_peak_dbtp:.2f}:LRA=11:print_format=json",
                "-f",
                "null",
                "-",
            ],
            "post-mastering loudness verification",
        )
        measured = _parse_loudnorm_stats(verify_proc.stderr)
        integrated_lufs = measured["input_i"]
        true_peak_dbtp = measured["input_tp"]
        lra = measured["input_lra"]

        errors: list[str] = []
        if true_peak_dbtp > max_true_peak_dbtp:
            errors.append(
                f"True peak {true_peak_dbtp:.2f} dBTP exceeds ceiling "
                f"{max_true_peak_dbtp:.2f} dBTP."
            )
        if abs(integrated_lufs - target_lufs) > tolerance_lu:
            errors.append(
                f"Integrated loudness {integrated_lufs:.2f} LUFS deviates from target "
                f"{target_lufs:.2f} LUFS by more than {tolerance_lu:.2f} LU."
            )
        if errors:
            raise RuntimeError("Audio mastering validation failed: " + " ".join(errors))

        return LoudnessReport(
            target_lufs=target_lufs,
            max_true_peak_dbtp=max_true_peak_dbtp,
            tolerance_lu=tolerance_lu,
            measured_integrated_lufs=integrated_lufs,
            measured_true_peak_dbtp=true_peak_dbtp,
            measured_lra=lra,
            passed=True,
            validation_errors=(),
        )

    def _export_format(
        self,
        *,
        fmt: FinalExportFormatSpec,
        visual_source_path: Path,
        mastered_audio_path: Path,
        subtitles_path: Path,
        output_dir: Path,
        duration_sec: float,
        framing_mode: Literal["crop", "pad"],
        end_card_text: str,
        end_card_duration_sec: float,
    ) -> FinalExportArtifact:
        w, h = fmt.width, fmt.height
        ratio_slug = fmt.aspect_ratio.replace(":", "_")
        main_part = output_dir / f".{fmt.name}_{ratio_slug}_main.mp4"
        end_card_part = output_dir / f".{fmt.name}_{ratio_slug}_endcard.mp4"
        end_card_ass = output_dir / f".{fmt.name}_{ratio_slug}_endcard.ass"
        final_path = output_dir / f"final_{ratio_slug}.mp4"

        if framing_mode == "pad":
            frame_filter = (
                f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
                f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1"
            )
        else:
            frame_filter = (
                f"scale={w}:{h}:force_original_aspect_ratio=increase,"
                f"crop={w}:{h},setsar=1"
            )

        sub_style, _, _, _ = _build_subtitle_style(fmt)
        subtitles_arg = subtitles_path.resolve().as_posix().replace("'", r"\'")
        vf_chain = f"{frame_filter},subtitles='{subtitles_arg}':force_style='{sub_style}'"

        self._run_capture(
            [
                self.ffmpeg_bin,
                "-y",
                "-i",
                str(visual_source_path),
                "-i",
                str(mastered_audio_path),
                "-vf",
                vf_chain,
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-r",
                "24",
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
                "-t",
                f"{duration_sec:.3f}",
                str(main_part),
            ],
            f"main export ({fmt.name} {fmt.aspect_ratio})",
        )

        _write_end_card_ass(
            end_card_ass,
            width=w,
            height=h,
            text=end_card_text,
            duration_sec=end_card_duration_sec,
        )
        end_ass_arg = end_card_ass.resolve().as_posix().replace("'", r"\'")
        self._run_capture(
            [
                self.ffmpeg_bin,
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"color=c=#1a1816:s={w}x{h}:r=24:d={end_card_duration_sec:.3f}",
                "-f",
                "lavfi",
                "-i",
                f"anullsrc=r=48000:cl=stereo:d={end_card_duration_sec:.3f}",
                "-vf",
                f"subtitles='{end_ass_arg}'",
                "-r",
                "24",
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
                "-shortest",
                str(end_card_part),
            ],
            f"end card render ({fmt.name} {fmt.aspect_ratio})",
        )

        temp_final = output_dir / f".{final_path.name}.tmp.mp4"
        self._run_capture(
            [
                self.ffmpeg_bin,
                "-y",
                "-i",
                str(main_part),
                "-i",
                str(end_card_part),
                "-filter_complex",
                "[0:v][0:a][1:v][1:a]concat=n=2:v=1:a=1[v][a]",
                "-map",
                "[v]",
                "-map",
                "[a]",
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
                str(temp_final),
            ],
            f"final export concat ({fmt.name} {fmt.aspect_ratio})",
        )
        temp_final.replace(final_path)
        for cleanup in (main_part, end_card_part, end_card_ass):
            cleanup.unlink(missing_ok=True)

        v_meta = validate_video_file(final_path, ffmpeg_bin=self.ffmpeg_bin)
        a_meta = validate_audio_file_ffmpeg(final_path, ffmpeg_bin=self.ffmpeg_bin)
        if v_meta.width != w or v_meta.height != h:
            raise RuntimeError(
                f"Export '{final_path.name}' dimensions {v_meta.width}x{v_meta.height} "
                f"do not match requested {w}x{h}."
            )

        return FinalExportArtifact(
            name=fmt.name,
            aspect_ratio=fmt.aspect_ratio,
            output_path=final_path,
            width=v_meta.width,
            height=v_meta.height,
            codec=v_meta.codec,
            fps=v_meta.fps if v_meta.fps is not None else 24.0,
            duration_sec=v_meta.duration_sec,
            audio_codec=a_meta.codec,
            sample_rate=a_meta.sample_rate,
            channels=a_meta.channels,
            subtitle_style=sub_style,
            framing_mode=framing_mode,
            end_card_included=True,
            validation_passed=True,
            sha256=_sha256_file(final_path),
        )

    def _probe_ffmpeg_version(self) -> str:
        proc = subprocess.run(
            [self.ffmpeg_bin, "-version"],
            check=False,
            capture_output=True,
            text=True,
        )
        first_line = proc.stdout.splitlines()[0] if proc.stdout else "unknown"
        return first_line.strip()

    def _run_capture(self, command: list[str], operation: str) -> subprocess.CompletedProcess[str]:
        proc = subprocess.run(command, check=False, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(
                f"FFmpeg failed during {operation}: "
                f"exit={proc.returncode}; stderr={proc.stderr.strip()}"
            )
        return proc
