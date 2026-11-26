from __future__ import annotations

import json
import wave
from pathlib import Path

import pytest
from typer.testing import CliRunner

from heritage_short.adapters.ffmpeg.final_assembler import (
    FfmpegFinalExporter,
    _build_subtitle_style,
)
from heritage_short.adapters.ffmpeg.video_validation import validate_video_file
from heritage_short.application.export_final import FinalExportDefaults
from heritage_short.bootstrap.wiring import build_services
from heritage_short.domain.models import Storyboard
from heritage_short.interfaces.cli.app import app
from heritage_short.ports.final_exporter import FinalExportFormatSpec


def _load_compact_storyboard(tmp_path: Path) -> tuple[Storyboard, Path]:
    raw = json.loads(Path("tests/fixtures/storyboard_valid.json").read_text(encoding="utf-8"))
    raw["shots"][0]["intended_duration_sec"] = 2.0
    raw["shots"][1]["intended_duration_sec"] = 2.0
    raw["music"]["target_duration_sec"] = 4.0
    raw["outputs"]["formats"] = [
        {"name": "vertical", "aspect_ratio": "9:16", "resolution": "360x640"},
        {"name": "horizontal", "aspect_ratio": "16:9", "resolution": "640x360"},
    ]
    sb = Storyboard.model_validate(raw)
    sb_path = tmp_path / "storyboard.json"
    sb_path.write_text(json.dumps(sb.model_dump(mode="json")), encoding="utf-8")
    return sb, sb_path


def test_subtitle_safe_areas_differ_for_vertical_and_horizontal() -> None:
    vert = FinalExportFormatSpec(name="vertical", aspect_ratio="9:16", width=1080, height=1920)
    horiz = FinalExportFormatSpec(name="horizontal", aspect_ratio="16:9", width=1920, height=1080)
    v_style, v_fs, v_margin_v, _v_mh = _build_subtitle_style(vert)
    h_style, h_fs, h_margin_v, _h_mh = _build_subtitle_style(horiz)
    assert v_margin_v > h_margin_v
    assert 6 <= v_fs <= 14
    assert 8 <= h_fs <= 16
    assert "Alignment=2" in v_style and "Alignment=2" in h_style


def test_audio_mastering_rejects_silent_or_corrupt_audio(tmp_path: Path) -> None:
    exporter = FfmpegFinalExporter()
    silent_wav = tmp_path / "silent.wav"
    with wave.open(str(silent_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(22050)
        wf.writeframes(b"\x00\x00" * 22050)

    with pytest.raises(RuntimeError, match="non-finite|silent|corrupt|Audio"):
        exporter._master_and_validate_audio(
            source_mix_path=silent_wav,
            mastered_path=tmp_path / "mastered.wav",
            target_lufs=-16.0,
            max_true_peak_dbtp=-1.0,
            tolerance_lu=2.0,
        )


def test_phase3_export_workflow_mastering_dual_aspect_manifest_cache_and_invalidation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HERITAGE_SHORT_RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.setenv("HERITAGE_SHORT_RUNS_JSONL", str(tmp_path / "runs.jsonl"))
    monkeypatch.setenv("HERITAGE_SHORT_SPEECH_PROVIDER", "mock")
    monkeypatch.setenv("HERITAGE_SHORT_IMAGE_PROVIDER", "mock")
    monkeypatch.setenv("HERITAGE_SHORT_VIDEO_PROVIDER", "mock")
    monkeypatch.setenv("HERITAGE_SHORT_MUSIC_PROVIDER", "mock")
    monkeypatch.setenv("HERITAGE_SHORT_IMAGE_WIDTH", "128")
    monkeypatch.setenv("HERITAGE_SHORT_IMAGE_HEIGHT", "128")
    monkeypatch.setenv("HERITAGE_SHORT_EXPORT_END_CARD_DURATION_SEC", "1.0")

    sb, sb_path = _load_compact_storyboard(tmp_path)
    services = build_services(tmp_path)

    # First run: full offline DAG -> mastered audio, 16:9 & 9:16 MP4s, release_manifest.json
    first = services.export_runner.run(sb)
    assert first.status == "succeeded"
    assert set(first.exports.keys()) == {"16:9", "9:16"}
    assert first.release_manifest_path is not None
    assert first.mastered_audio_path is not None

    manifest_path = Path(first.release_manifest_path)
    manifest_text = manifest_path.read_text(encoding="utf-8")
    manifest = json.loads(manifest_text)
    assert "/Users/" not in manifest_text
    assert str(tmp_path) not in manifest_text
    assert manifest["validation_passed"] is True
    assert manifest["subtitles"]["policy_passed"] is True
    assert manifest["audio_mastering"]["target_lufs"] == -14.0
    assert manifest["audio_mastering"]["max_true_peak_dbtp"] == -1.0
    assert manifest["audio_mastering"]["measured_true_peak_dbtp"] <= -1.0
    assert abs(manifest["audio_mastering"]["measured_integrated_lufs"] - (-14.0)) <= 2.0
    assert len(manifest["exports"]) == 2
    assert len(manifest["input_artifacts"]) >= 4

    export_16_9 = Path(first.exports["16:9"])
    export_9_16 = Path(first.exports["9:16"])
    meta_16_9 = validate_video_file(export_16_9)
    meta_9_16 = validate_video_file(export_9_16)
    assert (meta_16_9.width, meta_16_9.height) == (640, 360)
    assert (meta_9_16.width, meta_9_16.height) == (360, 640)
    # Includes 1.0s AI disclosure end card on top of >=4.0s main video
    assert meta_16_9.duration_sec >= 4.8
    assert meta_9_16.duration_sec >= 4.8

    # Cache reuse on second run
    second = services.export_runner.run(sb)
    assert second.status == "succeeded"
    assert second.succeeded_count == 0
    assert second.cached_count >= 1

    # Changing export framing mode invalidates ONLY global.assemble_final, not upstream tasks
    monkeypatch.setenv("HERITAGE_SHORT_EXPORT_FRAMING_MODE", "pad")
    services_pad = build_services(tmp_path)
    dry = services_pad.workflow_engine.build_dry_run(sb)
    by_id = {d.task_id: d for d in dry.decisions}
    assert by_id["global.assemble_final"].cache_status == "miss"
    assert by_id["shot.shot_001.generate_motion_video"].cache_status == "hit"
    assert by_id["global.generate_music_candidates"].cache_status == "hit"
    assert by_id["shot.shot_001.generate_narration"].cache_status == "hit"

    # Pad mode + force produces valid padded outputs
    third = services_pad.export_runner.run(sb, force=True)
    assert third.status == "succeeded"
    manifest_pad = json.loads(Path(third.release_manifest_path or "").read_text(encoding="utf-8"))
    assert all(item["framing_mode"] == "pad" for item in manifest_pad["exports"])

    # Tight tolerance failure propagates cleanly as failed workflow status
    services_strict = build_services(tmp_path)
    services_strict.export_runner.export_defaults = FinalExportDefaults(
        audio_target_lufs=-16.0,
        audio_max_true_peak_dbtp=-1.0,
        audio_loudness_tolerance_lu=0.0001,
        framing_mode="crop",
        end_card_duration_sec=1.0,
    )
    failed = services_strict.export_runner.run(sb, force=True)
    assert failed.status == "failed"
    assert failed.failed_count >= 1

    # CLI `export-final` command works end-to-end
    runner = CliRunner()
    cli_res = runner.invoke(app, ["export-final", str(sb_path)])
    assert cli_res.exit_code == 0, cli_res.output
    cli_json = json.loads(cli_res.stdout)
    assert cli_json["status"] == "succeeded"
    assert set(cli_json["exports"].keys()) == {"16:9", "9:16"}

    # Subtitle policy violation fails assemble_final cleanly
    bad_raw = sb.model_dump(mode="json")
    bad_raw["subtitles"]["english_subtitles"][0]["text"] = "x" * 60
    sb_bad_sub = Storyboard.model_validate(bad_raw)
    bad_sub_res = services.export_runner.run(sb_bad_sub, force=True)
    assert bad_sub_res.status == "failed"
    assert bad_sub_res.failed_count >= 1


def test_two_pass_loudnorm_transfers_measured_stats_and_enforces_strict_tp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    exporter = FfmpegFinalExporter()
    mix_wav = tmp_path / "mix.wav"
    mastered_wav = tmp_path / "mastered.wav"
    mix_wav.write_bytes(b"RIFFfake")

    commands: list[list[str]] = []
    call_idx = 0

    def fake_run_capture(cmd: list[str], operation: str) -> object:
        nonlocal call_idx
        del operation
        commands.append(cmd)
        call_idx += 1
        if call_idx == 1:
            stats = {
                "input_i": "-21.40",
                "input_tp": "-4.20",
                "input_lra": "6.10",
                "input_thresh": "-31.50",
                "target_offset": "0.40",
            }
            return type("P", (), {"stderr": json.dumps(stats)})()
        if call_idx == 2:
            mastered_wav.write_bytes(b"RIFFmastered")
            return type("P", (), {"stderr": ""})()
        # Pass 3: strict -1.00 dBTP ceiling must reject -0.99 dBTP
        verify_stats = {
            "input_i": "-16.05",
            "input_tp": "-0.99",
            "input_lra": "5.90",
            "input_thresh": "-26.00",
            "target_offset": "0.00",
        }
        return type("P", (), {"stderr": json.dumps(verify_stats)})()

    monkeypatch.setattr(exporter, "_run_capture", fake_run_capture)
    with pytest.raises(RuntimeError, match="exceeds ceiling"):
        exporter._master_and_validate_audio(
            source_mix_path=mix_wav,
            mastered_path=mastered_wav,
            target_lufs=-16.0,
            max_true_peak_dbtp=-1.0,
            tolerance_lu=2.0,
        )

    pass2_af = commands[1][commands[1].index("-af") + 1]
    assert "measured_I=-21.40" in pass2_af
    assert "measured_TP=-4.20" in pass2_af
    assert "measured_LRA=6.10" in pass2_af
    assert "measured_thresh=-31.50" in pass2_af
    assert "offset=0.40" in pass2_af
    assert "linear=true" in pass2_af
