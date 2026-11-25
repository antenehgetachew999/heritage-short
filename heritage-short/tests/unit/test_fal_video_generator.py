from __future__ import annotations

import base64
import io
import json
import subprocess
import tempfile
import urllib.error
from email.message import Message
from functools import lru_cache
from pathlib import Path
from typing import Any

import pytest

from heritage_short.adapters.ffmpeg.video_validation import discover_ffmpeg, validate_video_file
from heritage_short.adapters.hosted.fal_video_generator import (
    FalVideoGenerator,
    _compute_fps_and_frames,
)
from heritage_short.adapters.mock.video_generator import MockVideoGenerator
from heritage_short.application.generate_keyframes import (
    GenerateMotionVideoTaskHandler,
    ImageGenerationDefaults,
)
from heritage_short.application.ports.workflow_engine import (
    PermanentTaskError,
    TransientTaskError,
    WorkflowTask,
    WorkflowTaskContext,
)
from heritage_short.bootstrap.wiring import build_services
from heritage_short.domain.models import Storyboard
from heritage_short.infrastructure.settings import Settings
from heritage_short.ports.video_generator import (
    VideoGenerationRequest,
    VideoGenerationResult,
    VideoGeneratorPort,
)


@lru_cache(maxsize=1)
def _valid_mp4_bytes() -> bytes:
    ffmpeg_bin = discover_ffmpeg()
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "valid.mp4"
        proc = subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-f",
                "lavfi",
                "-i",
                "color=c=blue:s=64x64:d=0.3",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-r",
                "16",
                str(out),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, proc.stderr
        return out.read_bytes()


class _FakeHttpResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeHttpResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


def _make_keyframe(tmp_path: Path) -> Path:
    path = tmp_path / "shot_001_keyframe.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\nfake-png-payload")
    return path


def _make_request(tmp_path: Path, keyframe: Path, **overrides: Any) -> VideoGenerationRequest:
    defaults: dict[str, Any] = {
        "shot_id": "shot_001",
        "prompt": "Scene visual description",
        "motion_prompt": "Slow pan across the courtyard",
        "negative_prompt": "blurry, distorted",
        "output_path": tmp_path / "out.mp4",
        "keyframe_image": keyframe,
        "duration_sec": 7.0,
        "fps": 16.0,
        "width": 1280,
        "height": 720,
        "seed": 123,
        "draft_mode": True,
    }
    defaults.update(overrides)
    return VideoGenerationRequest(**defaults)


def test_fal_video_generator_payload_polling_and_draft_final_mapping(tmp_path: Path) -> None:
    keyframe = _make_keyframe(tmp_path)
    recorded_calls: list[tuple[str, str, dict[str, str], dict[str, Any] | None]] = []
    mp4_bytes = _valid_mp4_bytes()

    poll_sequence = [
        {"status": "IN_QUEUE"},
        {"status": "IN_PROGRESS"},
        {"status": "COMPLETED"},
    ]

    def fake_urlopen(req: Any, timeout: float = 0.0) -> _FakeHttpResponse:
        del timeout
        url = req.full_url
        method = req.get_method()
        headers = {k.lower(): v for k, v in req.header_items()}
        body = json.loads(req.data.decode("utf-8")) if req.data else None
        recorded_calls.append((method, url, headers, body))

        if method == "POST" and url == "https://queue.fal.run/fal-ai/wan-i2v":
            return _FakeHttpResponse(
                json.dumps(
                    {
                        "request_id": "req_abc",
                        "status": "IN_QUEUE",
                        "status_url": "https://queue.fal.run/fal-ai/wan-i2v/requests/req_abc/status",
                        "response_url": "https://queue.fal.run/fal-ai/wan-i2v/requests/req_abc",
                    }
                ).encode("utf-8")
            )
        if url.endswith("/status"):
            return _FakeHttpResponse(json.dumps(poll_sequence.pop(0)).encode("utf-8"))
        if url == "https://queue.fal.run/fal-ai/wan-i2v/requests/req_abc":
            return _FakeHttpResponse(
                json.dumps(
                    {
                        "video": {"url": "https://cdn.fal.media/output.mp4"},
                        "seed": 123,
                        "timings": {"inference": 14.25},
                    }
                ).encode("utf-8")
            )
        if url == "https://cdn.fal.media/output.mp4":
            return _FakeHttpResponse(mp4_bytes)
        raise AssertionError(f"Unexpected URL: {method} {url}")

    sleeps: list[float] = []
    gen = FalVideoGenerator(
        api_key="fal_secret_token_xyz",
        poll_interval_sec=2.0,
        timeout_sec=60.0,
        urlopen_fn=fake_urlopen,
        sleep_fn=sleeps.append,
    )
    assert "fal_secret_token_xyz" not in repr(gen)

    # Draft mode -> 480p, 5.0625s @ 16fps -> 81 frames (default 1.0x price)
    req_draft = _make_request(tmp_path, keyframe, draft_mode=True, duration_sec=5.0625, fps=16.0)
    res_draft = gen.generate_video(req_draft)

    post_method, post_url, post_headers, post_body = recorded_calls[0]
    assert post_method == "POST"
    assert post_url == "https://queue.fal.run/fal-ai/wan-i2v"
    assert post_headers["authorization"] == "Key fal_secret_token_xyz"
    assert post_body is not None
    expected_b64 = base64.b64encode(keyframe.read_bytes()).decode("ascii")
    assert post_body["image_url"] == f"data:image/png;base64,{expected_b64}"
    assert post_body["prompt"] == "Slow pan across the courtyard"
    assert "negative_prompt" not in post_body
    assert "negative_prompt_not_supported_by_fal_wan_i2v" in res_draft.limitations
    assert post_body["resolution"] == "480p"
    assert post_body["num_frames"] == 81
    assert post_body["frames_per_second"] == 16
    assert post_body["aspect_ratio"] == "16:9"
    assert post_body["seed"] == 123

    assert sleeps == [2.0, 2.0]
    assert res_draft.provider == "fal"
    assert res_draft.model == "fal-ai/wan-i2v"
    assert res_draft.cost_basis == "estimated-per-video-0.20-usd-480p-81f"
    assert res_draft.parameters["estimated_cost_usd"] == 0.20
    assert res_draft.parameters["requested_duration_sec"] == 5.0625
    assert res_draft.parameters["expected_generated_duration_sec"] == round(81 / 16, 4)
    assert res_draft.parameters["actual_duration_sec"] == res_draft.duration_sec
    assert res_draft.parameters["provider_inference_time_sec"] == 14.25
    assert res_draft.width == 64
    assert res_draft.height == 64
    assert res_draft.duration_sec > 0.2
    assert "fal_secret_token_xyz" not in json.dumps(res_draft.parameters)

    # Final mode -> 720p, 15.0s @ 30fps -> 90 frames @ 6fps (15.0s exact, 1.25x price)
    poll_sequence.extend([{"status": "COMPLETED"}])
    req_final = _make_request(
        tmp_path,
        keyframe,
        output_path=tmp_path / "final.mp4",
        draft_mode=False,
        duration_sec=15.0,
        fps=30.0,
    )
    res_final = gen.generate_video(req_final)
    post_bodies = [body for method, _url, _headers, body in recorded_calls if method == "POST"]
    final_post_body = post_bodies[1]
    assert final_post_body is not None
    assert final_post_body["resolution"] == "720p"
    assert final_post_body["num_frames"] == 90
    assert final_post_body["frames_per_second"] == 6
    assert res_final.cost_basis == "estimated-per-video-0.50-usd-720p-gt81f-1.25x"
    assert res_final.parameters["estimated_cost_usd"] == 0.50
    assert res_final.parameters["requested_duration_sec"] == 15.0
    assert res_final.parameters["expected_generated_duration_sec"] == 15.0
    assert any("fps_adjusted_from_30_to_6" in item for item in res_final.limitations)


@pytest.mark.parametrize("status_code", [400, 401, 403, 422])
def test_fal_video_generator_permanent_http_errors_and_secret_redaction(
    tmp_path: Path,
    status_code: int,
) -> None:
    keyframe = _make_keyframe(tmp_path)
    secret = "fal_super_secret_123"

    def fail_http(req: Any, timeout: float = 0.0) -> Any:
        del timeout
        raise urllib.error.HTTPError(
            req.full_url,
            status_code,
            "Bad Request",
            hdrs=Message(),
            fp=io.BytesIO(f"error using key {secret}".encode()),
        )

    gen = FalVideoGenerator(api_key=secret, urlopen_fn=fail_http)
    with pytest.raises(PermanentTaskError) as exc_info:
        gen.generate_video(_make_request(tmp_path, keyframe))
    assert secret not in str(exc_info.value)
    assert "[REDACTED]" in str(exc_info.value)


def test_fal_video_generator_transient_429_preserves_retry_after(tmp_path: Path) -> None:
    keyframe = _make_keyframe(tmp_path)
    secret = "fal_rate_secret_999"

    def fail_429(req: Any, timeout: float = 0.0) -> Any:
        del timeout
        headers = Message()
        headers["Retry-After"] = "12.5"
        raise urllib.error.HTTPError(
            req.full_url,
            429,
            "Too Many Requests",
            hdrs=headers,
            fp=io.BytesIO(f"rate limited {secret}".encode()),
        )

    gen = FalVideoGenerator(api_key=secret, urlopen_fn=fail_429)
    with pytest.raises(TransientTaskError) as exc_info:
        gen.generate_video(_make_request(tmp_path, keyframe))
    assert exc_info.value.retry_after_sec == 12.5
    assert secret not in str(exc_info.value)


def test_fal_video_generator_completed_with_error_and_malformed_result(tmp_path: Path) -> None:
    keyframe = _make_keyframe(tmp_path)
    mp4_bytes = _valid_mp4_bytes()

    # Case 1: COMPLETED status, but result_data contains provider error
    def completed_with_error(req: Any, timeout: float = 0.0) -> _FakeHttpResponse:
        del timeout
        if req.get_method() == "POST":
            return _FakeHttpResponse(json.dumps({"request_id": "req_err"}).encode())
        if req.full_url.endswith("/status"):
            return _FakeHttpResponse(json.dumps({"status": "COMPLETED"}).encode())
        return _FakeHttpResponse(
            json.dumps({"status": "FAILED", "error": "NSFW or invalid input"}).encode()
        )

    gen_err = FalVideoGenerator(api_key="k", urlopen_fn=completed_with_error)
    with pytest.raises(PermanentTaskError, match="provider error"):
        gen_err.generate_video(_make_request(tmp_path, keyframe))

    # Case 2: COMPLETED status, but missing/malformed video.url
    def missing_video_url(req: Any, timeout: float = 0.0) -> _FakeHttpResponse:
        del timeout
        if req.get_method() == "POST":
            return _FakeHttpResponse(json.dumps({"request_id": "req_bad_url"}).encode())
        if req.full_url.endswith("/status"):
            return _FakeHttpResponse(json.dumps({"status": "COMPLETED"}).encode())
        return _FakeHttpResponse(json.dumps({"video": {"url": "ftp://invalid"}}).encode())

    gen_bad_url = FalVideoGenerator(api_key="k", urlopen_fn=missing_video_url)
    with pytest.raises(PermanentTaskError, match="invalid video download URL"):
        gen_bad_url.generate_video(_make_request(tmp_path, keyframe))

    # Case 3: Lower FPS bound (<5 -> 5), 480p >81 frames -> 1.25x ($0.25), 720p <=81 frames -> $0.40
    seen_bodies: list[dict[str, Any]] = []

    def ok_handler(req: Any, timeout: float = 0.0) -> _FakeHttpResponse:
        del timeout
        if req.get_method() == "POST":
            seen_bodies.append(json.loads(req.data.decode("utf-8")))
            return _FakeHttpResponse(json.dumps({"request_id": "req_ok"}).encode())
        if req.full_url.endswith("/status"):
            return _FakeHttpResponse(json.dumps({"status": "COMPLETED"}).encode())
        if req.full_url.endswith("/requests/req_ok"):
            return _FakeHttpResponse(
                json.dumps({"video": {"url": "https://cdn.fal.media/ok.mp4"}}).encode()
            )
        return _FakeHttpResponse(mp4_bytes)

    gen_ok = FalVideoGenerator(api_key="k", urlopen_fn=ok_handler)
    res_480_gt81 = gen_ok.generate_video(
        _make_request(
            tmp_path,
            keyframe,
            output_path=tmp_path / "draft_gt81.mp4",
            draft_mode=True,
            duration_sec=6.0,
            fps=16.0,
        )
    )
    assert seen_bodies[0]["num_frames"] == 96
    assert seen_bodies[0]["frames_per_second"] == 16
    assert res_480_gt81.cost_basis == "estimated-per-video-0.25-usd-480p-gt81f-1.25x"
    assert res_480_gt81.parameters["estimated_cost_usd"] == 0.25

    res_720_81 = gen_ok.generate_video(
        _make_request(
            tmp_path,
            keyframe,
            output_path=tmp_path / "final_81.mp4",
            draft_mode=False,
            duration_sec=2.0,
            fps=2.0,
        )
    )
    assert seen_bodies[1]["frames_per_second"] == 24
    assert seen_bodies[1]["num_frames"] == 81
    assert any("fps_adjusted_from_2_to_24" in item for item in res_720_81.limitations)
    assert any(
        "duration_clamped_to_provider_minimum_3.3750s" in item
        for item in res_720_81.limitations
    )
    assert res_720_81.cost_basis == "estimated-per-video-0.40-usd-720p-81f"
    assert res_720_81.parameters["estimated_cost_usd"] == 0.40


def test_compute_fps_and_frames_joint_duration_optimization() -> None:
    # 6.5s at 24 FPS picks 91 frames @ 14 FPS (6.5s exact) instead of 100 @ 24 FPS (4.17s)
    fps, frames, expected_sec, notes = _compute_fps_and_frames(6.5, 24.0)
    assert (fps, frames, expected_sec) == (14, 91, 6.5)
    assert "fps_adjusted_from_24_to_14" in notes

    # Typical 6-8s storyboard shots stay within <= 0.02s of requested duration
    for shot_dur in (6.48, 6.84, 7.56, 7.92):
        s_fps, s_frames, s_exp, _ = _compute_fps_and_frames(shot_dur, 30.0)
        assert 5 <= s_fps <= 24
        assert 81 <= s_frames <= 100
        assert abs(s_exp - shot_dur) <= 0.025

    # Short request below minimum representable duration (81 / 24 = 3.375s)
    min_fps, min_frames, min_exp, min_notes = _compute_fps_and_frames(2.0, 16.0)
    assert (min_fps, min_frames, min_exp) == (24, 81, 3.375)
    assert any("duration_clamped_to_provider_minimum" in n for n in min_notes)

    # Long request above maximum representable duration (100 / 5 = 20.0s)
    max_fps, max_frames, max_exp, max_notes = _compute_fps_and_frames(25.0, 24.0)
    assert (max_fps, max_frames, max_exp) == (5, 100, 20.0)
    assert any("duration_clamped_to_provider_maximum" in n for n in max_notes)

    # Deterministic tie-breaking: 5.0s exact matches prefer FPS closest to requested FPS
    fps_near_16, frames_near_16, exp_16, _ = _compute_fps_and_frames(5.0, 16.0)
    assert (fps_near_16, frames_near_16, exp_16) == (17, 85, 5.0)
    fps_near_20, frames_near_20, exp_20, _ = _compute_fps_and_frames(5.0, 20.0)
    assert (fps_near_20, frames_near_20, exp_20) == (20, 100, 5.0)


def test_fal_video_generator_network_and_polling_timeouts(tmp_path: Path) -> None:
    keyframe = _make_keyframe(tmp_path)

    def fail_timeout(req: Any, timeout: float = 0.0) -> Any:
        del req, timeout
        raise TimeoutError("socket timed out")

    gen_net = FalVideoGenerator(api_key="k", urlopen_fn=fail_timeout)
    with pytest.raises(TransientTaskError):
        gen_net.generate_video(_make_request(tmp_path, keyframe))

    # Polling timeout
    clock = iter([0.0, 5.0, 11.0])

    def always_in_progress(req: Any, timeout: float = 0.0) -> _FakeHttpResponse:
        del timeout
        if req.get_method() == "POST":
            return _FakeHttpResponse(json.dumps({"request_id": "req_1"}).encode("utf-8"))
        return _FakeHttpResponse(json.dumps({"status": "IN_PROGRESS"}).encode("utf-8"))

    gen_poll = FalVideoGenerator(
        api_key="k",
        poll_interval_sec=1.0,
        timeout_sec=10.0,
        urlopen_fn=always_in_progress,
        sleep_fn=lambda _s: None,
        monotonic_fn=lambda: next(clock),
    )
    with pytest.raises(TransientTaskError, match="timed out"):
        gen_poll.generate_video(_make_request(tmp_path, keyframe))


def test_video_validation_rejects_empty_and_corrupt_files(tmp_path: Path) -> None:
    empty_mp4 = tmp_path / "empty.mp4"
    empty_mp4.write_bytes(b"")
    with pytest.raises(ValueError, match="empty"):
        validate_video_file(empty_mp4)

    corrupt_mp4 = tmp_path / "corrupt.mp4"
    corrupt_mp4.write_bytes(b"not a real mp4 file at all")
    with pytest.raises(ValueError):
        validate_video_file(corrupt_mp4)

    # Task handler also rejects corrupt output before publication
    class _CorruptVideoGen(VideoGeneratorPort):
        def generate_video(self, request: VideoGenerationRequest) -> VideoGenerationResult:
            request.output_path.parent.mkdir(parents=True, exist_ok=True)
            request.output_path.write_bytes(b"corrupt-mp4-bytes")
            return VideoGenerationResult(
                shot_id=request.shot_id,
                video_path=request.output_path,
                width=512,
                height=512,
                seed=1,
                provider="fal",
                model="fal-ai/wan-i2v",
                revision="queue-v1",
                device="remote-api",
                latency_ms=10,
            )

        def release(self) -> None:
            return None

    sb = Storyboard.model_validate(
        json.loads(Path("tests/fixtures/storyboard_valid.json").read_text(encoding="utf-8"))
    )
    kf = _make_keyframe(tmp_path)
    staging = tmp_path / "staging"
    staging.mkdir()
    handler = GenerateMotionVideoTaskHandler(
        video_generator=_CorruptVideoGen(),
        defaults=ImageGenerationDefaults(provider="fal"),
        asset_root=tmp_path,
        video_validator=validate_video_file,
    )
    ctx = WorkflowTaskContext(
        run_id="run_test",
        storyboard=sb,
        task=WorkflowTask(
            task_id="shot.shot_001.generate_motion_video",
            stage="generate_motion_video",
            shot_id="shot_001",
            dependencies=("shot.shot_001.generate_keyframe",),
        ),
        attempt=1,
        fingerprint="fp_1",
        staging_dir=staging,
        upstream_artifacts={"shot.shot_001.generate_keyframe": (kf,)},
        upstream_hashes={},
    )
    with pytest.raises(PermanentTaskError, match="invalid output"):
        handler(ctx)


def test_wiring_defaults_credentials_and_fingerprint_invalidation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("HERITAGE_SHORT_VIDEO_PROVIDER", raising=False)
    monkeypatch.delenv("HERITAGE_SHORT_VIDEO_API_KEY", raising=False)
    monkeypatch.delenv("FAL_KEY", raising=False)

    # Default remains MockVideoGenerator
    services_mock = build_services(tmp_path)
    assert isinstance(services_mock.video_generator, MockVideoGenerator)

    sb = Storyboard.model_validate(
        json.loads(Path("tests/fixtures/storyboard_valid.json").read_text(encoding="utf-8"))
    )
    plan_mock = services_mock.workflow_engine.build_dry_run(sb)
    fp_mock = next(
        t.fingerprint
        for t in plan_mock.decisions
        if t.task_id == "shot.shot_001.generate_motion_video"
    )

    # Missing credentials fail clearly when video_provider=fal
    monkeypatch.setenv("HERITAGE_SHORT_VIDEO_PROVIDER", "fal")
    with pytest.raises(ValueError, match="HERITAGE_SHORT_VIDEO_API_KEY or FAL_KEY"):
        build_services(tmp_path)

    # FAL_KEY fallback works and changes fingerprint
    monkeypatch.setenv("FAL_KEY", "fal_env_key_123")
    services_fal = build_services(tmp_path)
    assert isinstance(services_fal.video_generator, FalVideoGenerator)
    plan_fal = services_fal.workflow_engine.build_dry_run(sb)
    fp_fal = next(
        t.fingerprint
        for t in plan_fal.decisions
        if t.task_id == "shot.shot_001.generate_motion_video"
    )
    assert fp_fal != fp_mock

    # Changing video_model_id changes fingerprint
    monkeypatch.setenv("HERITAGE_SHORT_VIDEO_MODEL_ID", "fal-ai/wan/v2.2-a14b/image-to-video")
    services_fal2 = build_services(tmp_path)
    plan_fal2 = services_fal2.workflow_engine.build_dry_run(sb)
    fp_fal2 = next(
        t.fingerprint
        for t in plan_fal2.decisions
        if t.task_id == "shot.shot_001.generate_motion_video"
    )
    assert fp_fal2 != fp_fal

    # Unknown video_provider fails clearly
    monkeypatch.setenv("HERITAGE_SHORT_VIDEO_PROVIDER", "unknown_provider")
    with pytest.raises(ValueError):
        Settings()
