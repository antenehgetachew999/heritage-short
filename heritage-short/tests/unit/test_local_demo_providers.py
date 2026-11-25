from __future__ import annotations

import json
import shutil
import threading
import wave
from pathlib import Path
from typing import Any

import pytest

from heritage_short.adapters.ffmpeg.audio_validation import validate_audio_file_ffmpeg
from heritage_short.adapters.ffmpeg.video_validation import validate_video_file
from heritage_short.adapters.hosted.fal_music_generator import FalMusicGenerator
from heritage_short.adapters.hosted.fal_video_generator import FalVideoGenerator
from heritage_short.adapters.local.cinematic_video_generator import (
    SUPPORTED_CAMERA_MOTIONS,
    LocalCinematicVideoGenerator,
    resolve_ffmpeg_executable,
    select_camera_motion,
)
from heritage_short.adapters.local.soundtrack_provider import (
    DEFAULT_MUSIC_ASSETS_DIR,
    LocalBundledMusicGenerator,
    LocalProceduralMusicGenerator,
)
from heritage_short.adapters.mock.image_generator import MockImageGenerator
from heritage_short.adapters.mock.music_generator import MockMusicGenerator
from heritage_short.adapters.mock.video_generator import MockVideoGenerator
from heritage_short.application.ports.workflow_engine import PermanentTaskError
from heritage_short.bootstrap.wiring import build_services
from heritage_short.ports.image_generator import ImageGenerationRequest
from heritage_short.ports.music_generator import MusicGenerationRequest
from heritage_short.ports.video_generator import VideoGenerationRequest


def _make_keyframe(tmp_path: Path, name: str, width: int, height: int) -> Path:
    gen = MockImageGenerator()
    out = tmp_path / name
    gen.generate_image(
        ImageGenerationRequest(
            shot_id="shot_001",
            prompt="Warm sunlight on stone wall",
            output_path=out,
            width=width,
            height=height,
            seed=42,
        )
    )
    return out


def test_cinematic_video_all_motions_portrait_landscape_and_fades(tmp_path: Path) -> None:
    landscape_img = _make_keyframe(tmp_path, "landscape.png", 160, 96)
    portrait_img = _make_keyframe(tmp_path, "portrait.png", 96, 160)

    gen = LocalCinematicVideoGenerator(fade_duration_sec=0.25)

    for motion in SUPPORTED_CAMERA_MOTIONS:
        out_mp4 = tmp_path / f"clip_{motion}.mp4"
        res = gen.generate_video(
            VideoGenerationRequest(
                shot_id="shot_001",
                prompt="Family courtyard",
                motion_prompt=f"camera {motion.replace('_', ' ')}",
                keyframe_image=landscape_img if motion != "pan_up" else portrait_img,
                output_path=out_mp4,
                duration_sec=1.2,
                fps=12.0,
                width=128,
                height=128,
                seed=7,
            )
        )
        assert out_mp4.is_file()
        assert res.provider == "local-ffmpeg"
        assert res.parameters["camera_motion"] == motion
        assert res.width == 128
        assert res.height == 128
        assert abs(res.duration_sec - 1.2) <= 0.2
        meta = validate_video_file(out_mp4)
        assert meta.width == 128
        assert meta.height == 128

    # Deterministic motion selection with same inputs
    m1 = select_camera_motion(motion_prompt=None, prompt="courtyard", shot_id="s1", seed=42)
    m2 = select_camera_motion(motion_prompt=None, prompt="courtyard", shot_id="s1", seed=42)
    assert m1 == m2


def test_cinematic_video_error_handling_and_cancellation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    img = _make_keyframe(tmp_path, "kf.png", 128, 128)

    # Missing FFmpeg override
    with pytest.raises(RuntimeError, match="not found or not executable"):
        resolve_ffmpeg_executable("/nonexistent/bin/ffmpeg-missing")

    # Missing PATH + failed fallback
    monkeypatch.setattr("shutil.which", lambda _name: None)
    monkeypatch.setattr(
        "heritage_short.adapters.local.cinematic_video_generator.get_ffmpeg_exe",
        lambda: (_ for _ in ()).throw(RuntimeError("no binary")),
    )
    with pytest.raises(RuntimeError, match="FFmpeg is not available"):
        resolve_ffmpeg_executable(None)
    monkeypatch.undo()

    gen = LocalCinematicVideoGenerator()
    # Missing image
    with pytest.raises(RuntimeError, match="missing"):
        gen.generate_video(
            VideoGenerationRequest(
                shot_id="s1",
                prompt="p",
                keyframe_image=tmp_path / "missing.png",
                output_path=tmp_path / "out.mp4",
            )
        )

    # Cancelled run cleans temp files
    cancel_ev = threading.Event()
    cancel_ev.set()
    cancelled_gen = LocalCinematicVideoGenerator(cancel_event=cancel_ev)
    out_cancelled = tmp_path / "cancelled.mp4"
    with pytest.raises(RuntimeError, match="cancelled"):
        cancelled_gen.generate_video(
            VideoGenerationRequest(
                shot_id="s1",
                prompt="p",
                keyframe_image=img,
                output_path=out_cancelled,
                duration_sec=1.0,
                fps=10.0,
                width=128,
                height=128,
            )
        )
    assert not out_cancelled.exists()
    assert not list(tmp_path.glob("*.tmp.mp4"))

    # FFmpeg execution failure
    bad_img = tmp_path / "corrupt.png"
    bad_img.write_bytes(b"not-a-valid-png")
    with pytest.raises(RuntimeError, match="FFmpeg failed"):
        gen.generate_video(
            VideoGenerationRequest(
                shot_id="s1",
                prompt="p",
                keyframe_image=bad_img,
                output_path=tmp_path / "bad.mp4",
                duration_sec=1.0,
                fps=10.0,
                width=128,
                height=128,
            )
        )


def test_bundled_music_selection_looping_trimming_fades_volume_and_errors(
    tmp_path: Path,
) -> None:
    manifest = json.loads((DEFAULT_MUSIC_ASSETS_DIR / "LICENSE_MANIFEST.json").read_text())
    assert len(manifest["tracks"]) == 4
    for tr in manifest["tracks"]:
        assert tr["license"] == "CC0-1.0"
        assert (DEFAULT_MUSIC_ASSETS_DIR / tr["filename"]).is_file()

    # Short trimmed + faded + volume-scaled candidate
    gen_short = LocalBundledMusicGenerator(volume=0.5, fade_in_sec=0.2, fade_out_sec=0.2)
    res_short = gen_short.generate_candidates(
        MusicGenerationRequest(
            project_id="demo",
            mode="instrumental",
            mood="emotional nostalgic",
            style="piano",
            target_duration_sec=2.0,
            output_dir=tmp_path / "short",
            candidate_count=2,
        )
    )
    assert res_short.provider == "local-bundled"
    assert len(res_short.candidates) == 2
    assert res_short.candidates[0].parameters["track_id"] == "emotional_piano"
    assert res_short.candidates[0].parameters["trimmed"] is True
    assert res_short.candidates[0].parameters["license"] == "CC0-1.0"
    meta_short = validate_audio_file_ffmpeg(res_short.candidates[0].audio_path)
    assert abs(meta_short.duration_sec - 2.0) <= 0.15

    # Looped beyond source 8s duration
    gen_loop = LocalBundledMusicGenerator(volume=1.0, fade_in_sec=0.2, fade_out_sec=0.2)
    res_loop = gen_loop.generate_candidates(
        MusicGenerationRequest(
            project_id="demo",
            mode="instrumental",
            mood="calm historical",
            style="heritage",
            target_duration_sec=9.5,
            output_dir=tmp_path / "loop",
            candidate_count=1,
        )
    )
    assert res_loop.candidates[0].parameters["track_id"] == "calm_historical"
    assert res_loop.candidates[0].parameters["looped"] is True
    meta_loop = validate_audio_file_ffmpeg(res_loop.candidates[0].audio_path)
    assert abs(meta_loop.duration_sec - 9.5) <= 0.2

    # Missing assets directory error
    broken = LocalBundledMusicGenerator(assets_dir=tmp_path / "missing_assets")
    with pytest.raises(PermanentTaskError, match="manifest missing"):
        broken.generate_candidates(
            MusicGenerationRequest(
                project_id="demo",
                mode="instrumental",
                mood="calm",
                style="ambient",
                target_duration_sec=2.0,
                output_dir=tmp_path / "broken",
            )
        )


def test_procedural_music_determinism_midi_and_wav(tmp_path: Path) -> None:
    gen = LocalProceduralMusicGenerator(generate_midi=True)
    req1 = MusicGenerationRequest(
        project_id="proc_demo",
        mode="instrumental",
        mood="nostalgic",
        style="piano",
        instruments=("piano",),
        tempo_bpm=84,
        key="Dm",
        target_duration_sec=2.0,
        output_dir=tmp_path / "run1",
        candidate_count=1,
        seed=123,
    )
    req2 = MusicGenerationRequest(
        project_id="proc_demo",
        mode="instrumental",
        mood="nostalgic",
        style="piano",
        instruments=("piano",),
        tempo_bpm=84,
        key="Dm",
        target_duration_sec=2.0,
        output_dir=tmp_path / "run2",
        candidate_count=1,
        seed=123,
    )
    r1 = gen.generate_candidates(req1)
    r2 = gen.generate_candidates(req2)

    wav1 = r1.candidates[0].audio_path
    wav2 = r2.candidates[0].audio_path
    mid1 = Path(r1.candidates[0].parameters["midi_path"])
    assert wav1.read_bytes() == wav2.read_bytes()
    assert mid1.is_file()
    assert mid1.read_bytes().startswith(b"MThd")
    with wave.open(str(wav1), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getframerate() == 22050
        assert abs((wf.getnframes() / wf.getframerate()) - 2.0) <= 0.05


def test_end_to_end_local_demo_workflow_and_provider_preservation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shutil.copytree("schema", tmp_path / "schema")
    raw = json.loads(Path("tests/fixtures/storyboard_valid.json").read_text(encoding="utf-8"))
    raw["shots"][0]["intended_duration_sec"] = 1.5
    raw["shots"][1]["intended_duration_sec"] = 1.5
    raw["shots"][0]["motion_prompt"] = "slow zoom in on courtyard"
    raw["shots"][1]["motion_prompt"] = "gentle pan right across doorway"
    raw["music"]["target_duration_sec"] = 3.0
    raw["outputs"]["formats"] = [
        {"name": "vertical", "aspect_ratio": "9:16", "resolution": "360x640"},
        {"name": "horizontal", "aspect_ratio": "16:9", "resolution": "640x360"},
    ]
    sb_path = tmp_path / "storyboards" / "demo.json"
    sb_path.parent.mkdir(parents=True, exist_ok=True)
    sb_path.write_text(json.dumps(raw), encoding="utf-8")

    monkeypatch.setenv("HERITAGE_SHORT_RUNTIME_DIR", str(tmp_path / "pipeline-data"))
    monkeypatch.setenv("HERITAGE_SHORT_RUNS_JSONL", str(tmp_path / "runs.jsonl"))
    monkeypatch.setenv("HERITAGE_SHORT_SPEECH_PROVIDER", "mock")
    monkeypatch.setenv("HERITAGE_SHORT_IMAGE_PROVIDER", "mock")
    monkeypatch.setenv("HERITAGE_SHORT_IMAGE_WIDTH", "128")
    monkeypatch.setenv("HERITAGE_SHORT_IMAGE_HEIGHT", "128")
    monkeypatch.setenv("HERITAGE_SHORT_EXPORT_END_CARD_DURATION_SEC", "1.0")
    monkeypatch.setenv("HERITAGE_SHORT_VIDEO_PROVIDER", "local")
    monkeypatch.setenv("HERITAGE_SHORT_MUSIC_PROVIDER", "local")

    services = build_services(tmp_path)
    assert isinstance(services.video_generator, LocalCinematicVideoGenerator)
    assert isinstance(services.export_runner.music_generator, LocalBundledMusicGenerator)

    sb = services.validator.validate_file(sb_path).storyboard
    export_out = services.export_runner.run(sb)
    assert export_out.status == "succeeded"
    assert Path(export_out.exports["16:9"]).is_file()
    assert Path(export_out.exports["9:16"]).is_file()
    assert export_out.release_manifest_path is not None

    # Procedural provider wiring
    monkeypatch.setenv("HERITAGE_SHORT_MUSIC_PROVIDER", "procedural")
    proc_services = build_services(tmp_path)
    assert isinstance(proc_services.export_runner.music_generator, LocalProceduralMusicGenerator)

    # Mock and fal providers remain available
    monkeypatch.setenv("HERITAGE_SHORT_VIDEO_PROVIDER", "mock")
    monkeypatch.setenv("HERITAGE_SHORT_MUSIC_PROVIDER", "mock")
    mock_services = build_services(tmp_path)
    assert isinstance(mock_services.video_generator, MockVideoGenerator)
    assert isinstance(mock_services.export_runner.music_generator, MockMusicGenerator)

    monkeypatch.setenv("HERITAGE_SHORT_VIDEO_PROVIDER", "fal")
    monkeypatch.setenv("HERITAGE_SHORT_MUSIC_PROVIDER", "fal")
    monkeypatch.setenv("FAL_KEY", "test-key-offline")
    fal_services = build_services(tmp_path)
    assert isinstance(fal_services.video_generator, FalVideoGenerator)
    assert isinstance(fal_services.export_runner.music_generator, FalMusicGenerator)

    # Unused variable guard for mypy/ruff
    assert isinstance(sb.project.project_id, str) and len(sb.project.project_id) > 0
    _ = Any
