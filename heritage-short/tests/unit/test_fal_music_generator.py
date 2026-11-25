from __future__ import annotations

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

from heritage_short.adapters.ffmpeg.audio_validation import validate_audio_file_ffmpeg
from heritage_short.adapters.ffmpeg.video_validation import discover_ffmpeg
from heritage_short.adapters.hosted.fal_music_generator import (
    FAL_ACE_STEP_USD_PER_SEC,
    FalMusicGenerator,
)
from heritage_short.adapters.mock.music_generator import (
    MockMusicGenerator,
    _write_instrumental_wav,
)
from heritage_short.application.ports.workflow_engine import (
    PermanentTaskError,
    TransientTaskError,
)
from heritage_short.bootstrap.wiring import build_services
from heritage_short.domain.models import Storyboard
from heritage_short.infrastructure.settings import Settings
from heritage_short.ports.music_generator import MusicGenerationRequest, MusicGeneratorPort


@lru_cache(maxsize=1)
def _valid_wav_bytes() -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "sample.wav"
        _write_instrumental_wav(
            path,
            duration_sec=2.0,
            base_freq_hz=220.0,
            tempo_bpm=80,
            sample_rate=48000,
        )
        return path.read_bytes()


@lru_cache(maxsize=1)
def _valid_mp3_bytes() -> bytes:
    ffmpeg_bin = discover_ffmpeg()
    with tempfile.TemporaryDirectory() as tmp:
        wav_path = Path(tmp) / "src.wav"
        mp3_path = Path(tmp) / "sample.mp3"
        _write_instrumental_wav(wav_path, duration_sec=1.5, base_freq_hz=261.6, tempo_bpm=90)
        proc = subprocess.run(
            [ffmpeg_bin, "-y", "-i", str(wav_path), "-c:a", "libmp3lame", str(mp3_path)],
            check=False,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, proc.stderr
        return mp3_path.read_bytes()


class _FakeHttpResponse:
    def __init__(self, body: bytes, *, content_type: str | None = None) -> None:
        self._body = body
        self.headers = {"Content-Type": content_type} if content_type else {}

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeHttpResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


def _make_request(tmp_path: Path, **overrides: Any) -> MusicGenerationRequest:
    defaults: dict[str, Any] = {
        "project_id": "proj_01",
        "mode": "instrumental",
        "mood": "warm nostalgic",
        "style": "acoustic folk",
        "target_duration_sec": 2.0,
        "output_dir": tmp_path / "cands",
        "instruments": ("acoustic guitar", "soft piano"),
        "tempo_bpm": 78,
        "key": "G major",
        "shot_music_cues": (("shot_001", "gentle opening"),),
        "candidate_count": 2,
        "seed": 100,
    }
    defaults.update(overrides)
    return MusicGenerationRequest(**defaults)


def test_fal_music_generator_payload_polling_seeds_and_cost_metadata(tmp_path: Path) -> None:
    wav_bytes = _valid_wav_bytes()
    recorded_posts: list[tuple[str, dict[str, str], dict[str, Any]]] = []
    req_counter = 0
    poll_map: dict[str, list[str]] = {}

    def fake_urlopen(req: Any, timeout: float = 0.0) -> _FakeHttpResponse:
        nonlocal req_counter
        del timeout
        url = req.full_url
        method = req.get_method()
        headers = {k.lower(): v for k, v in req.header_items()}
        if method == "POST":
            assert url == "https://queue.fal.run/fal-ai/ace-step"
            body = json.loads(req.data.decode("utf-8"))
            recorded_posts.append((url, headers, body))
            req_counter += 1
            rid = f"req_{req_counter}"
            poll_map[rid] = ["IN_QUEUE", "IN_PROGRESS", "COMPLETED"]
            return _FakeHttpResponse(
                json.dumps(
                    {
                        "request_id": rid,
                        "status": "IN_QUEUE",
                        "status_url": f"https://queue.fal.run/fal-ai/ace-step/requests/{rid}/status",
                        "response_url": f"https://queue.fal.run/fal-ai/ace-step/requests/{rid}",
                    }
                ).encode()
            )
        if url.endswith("/status"):
            rid = url.split("/")[-2]
            return _FakeHttpResponse(json.dumps({"status": poll_map[rid].pop(0)}).encode())
        if "/requests/" in url:
            rid = url.split("/")[-1]
            seed_val = 100 if rid == "req_1" else 101
            return _FakeHttpResponse(
                json.dumps(
                    {
                        "audio": {
                            "url": f"https://cdn.fal.media/{rid}.wav",
                            "content_type": "audio/wav",
                        },
                        "seed": seed_val,
                    }
                ).encode()
            )
        if url.startswith("https://cdn.fal.media/"):
            return _FakeHttpResponse(wav_bytes, content_type="audio/wav")
        raise AssertionError(f"Unexpected URL: {method} {url}")

    sleeps: list[float] = []
    gen = FalMusicGenerator(
        api_key="fal_music_secret_key",
        poll_interval_sec=1.5,
        timeout_sec=60.0,
        urlopen_fn=fake_urlopen,
        sleep_fn=sleeps.append,
    )
    port_gen: MusicGeneratorPort = gen
    assert callable(port_gen.generate_candidates)
    assert callable(port_gen.release)
    assert "fal_music_secret_key" not in repr(gen)

    res = gen.generate_candidates(_make_request(tmp_path, candidate_count=2, seed=100))
    assert len(res.candidates) == 2
    assert res.provider == "fal"
    assert res.model == "fal-ai/ace-step"
    assert res.revision is None
    assert res.cost_basis == f"estimated-per-second-{FAL_ACE_STEP_USD_PER_SEC:.4f}-usd-ace-step"
    assert sleeps == [1.5, 1.5, 1.5, 1.5]

    for idx, cand in enumerate(res.candidates):
        _url, headers, post_body = recorded_posts[idx]
        assert headers["authorization"] == "Key fal_music_secret_key"
        assert post_body["lyrics"] == "[inst]"
        assert post_body["duration"] == 2.0
        assert post_body["number_of_steps"] == 27
        assert post_body["seed"] == 100 + idx
        assert "instrumental" in post_body["tags"]
        assert "warm nostalgic" in post_body["tags"]
        assert "acoustic folk" in post_body["tags"]
        assert "acoustic guitar" in post_body["tags"]
        assert "78 bpm" in post_body["tags"]
        assert "key of G major" in post_body["tags"]
        assert "gentle opening" in post_body["tags"]

        assert cand.status == "succeeded"
        assert cand.validation_status == "valid"
        assert cand.audio_format == "wav"
        assert cand.sample_rate == 48000
        assert cand.channels == 1
        assert abs(cand.duration_sec - 2.0) < 0.05
        assert cand.seed == 100 + idx
        assert cand.revision is None
        assert cand.parameters["request_id"] == f"req_{idx + 1}"
        assert cand.parameters["estimated_cost_usd"] == round(cand.duration_sec * 0.0002, 6)
        assert "fal_music_secret_key" not in json.dumps(cand.parameters)


def test_fal_music_generator_mp3_conversion_preserves_original_and_rejects_song_mode(
    tmp_path: Path,
) -> None:
    mp3_bytes = _valid_mp3_bytes()

    def fake_mp3_urlopen(req: Any, timeout: float = 0.0) -> _FakeHttpResponse:
        del timeout
        if req.get_method() == "POST":
            return _FakeHttpResponse(json.dumps({"request_id": "req_mp3"}).encode())
        if req.full_url.endswith("/status"):
            return _FakeHttpResponse(json.dumps({"status": "COMPLETED"}).encode())
        if req.full_url.endswith("/requests/req_mp3"):
            return _FakeHttpResponse(
                json.dumps({"audio": {"url": "https://cdn.fal.media/track.mp3"}}).encode()
            )
        return _FakeHttpResponse(mp3_bytes, content_type="audio/mpeg")

    gen = FalMusicGenerator(api_key="k", urlopen_fn=fake_mp3_urlopen)

    with pytest.raises(PermanentTaskError, match="instrumental"):
        gen.generate_candidates(_make_request(tmp_path, mode="song", lyrics="la la"))

    with pytest.raises(PermanentTaskError, match="positive"):
        gen.generate_candidates(_make_request(tmp_path, target_duration_sec=0.0))

    res = gen.generate_candidates(
        _make_request(tmp_path, candidate_count=1, target_duration_sec=1.5)
    )
    cand = res.candidates[0]
    assert cand.status == "succeeded"
    assert cand.audio_path.name == "cand_01.wav"
    assert cand.audio_path.exists()
    orig_path = Path(cand.parameters["original_audio_path"])
    assert orig_path.name == "cand_01.orig.mp3"
    assert orig_path.exists()
    assert "converted_from_mp3_to_wav_original_preserved" in cand.limitations


def test_fal_music_generator_errors_timeouts_redaction_and_partial_failure(
    tmp_path: Path,
) -> None:
    wav_bytes = _valid_wav_bytes()
    secret = "fal_secret_music_987"

    # 1. Permanent HTTP 401 with secret redaction
    def fail_401(req: Any, timeout: float = 0.0) -> Any:
        del timeout
        raise urllib.error.HTTPError(
            req.full_url, 401, "Unauthorized", hdrs=Message(),
            fp=io.BytesIO(f"bad token {secret}".encode()),
        )

    gen_401 = FalMusicGenerator(api_key=secret, urlopen_fn=fail_401)
    res_401 = gen_401.generate_candidates(_make_request(tmp_path, candidate_count=1))
    assert res_401.candidates[0].status == "failed"
    err_msg_401 = res_401.candidates[0].error or ""
    assert secret not in err_msg_401
    assert "[REDACTED]" in err_msg_401
    assert "401" in err_msg_401

    # 2. Transient HTTP 429 preserves Retry-After
    def fail_429(req: Any, timeout: float = 0.0) -> Any:
        del timeout
        hdrs = Message()
        hdrs["Retry-After"] = "7.5"
        raise urllib.error.HTTPError(
            req.full_url, 429, "Too Many Requests", hdrs=hdrs, fp=io.BytesIO(b"rate limit")
        )

    gen_429 = FalMusicGenerator(api_key=secret, urlopen_fn=fail_429)
    with pytest.raises(TransientTaskError) as err_429:
        gen_429.generate_candidates(_make_request(tmp_path, candidate_count=1))
    assert err_429.value.retry_after_sec == 7.5

    # 3. Network timeout & polling timeout -> TransientTaskError
    def fail_timeout(req: Any, timeout: float = 0.0) -> Any:
        del req, timeout
        raise TimeoutError("timed out")

    gen_net = FalMusicGenerator(api_key=secret, urlopen_fn=fail_timeout)
    with pytest.raises(TransientTaskError):
        gen_net.generate_candidates(_make_request(tmp_path, candidate_count=1))

    clock = iter([0.0, 0.0, 2.0, 12.0])

    def stuck_in_progress(req: Any, timeout: float = 0.0) -> _FakeHttpResponse:
        del timeout
        if req.get_method() == "POST":
            return _FakeHttpResponse(json.dumps({"request_id": "req_stuck"}).encode())
        return _FakeHttpResponse(json.dumps({"status": "IN_PROGRESS"}).encode())

    gen_poll_to = FalMusicGenerator(
        api_key=secret,
        poll_interval_sec=1.0,
        timeout_sec=10.0,
        urlopen_fn=stuck_in_progress,
        sleep_fn=lambda _s: None,
        monotonic_fn=lambda: next(clock),
    )
    with pytest.raises(TransientTaskError, match="timed out"):
        gen_poll_to.generate_candidates(_make_request(tmp_path, candidate_count=1))

    # 4. Partial candidate failure: cand_01 succeeds, cand_02 has COMPLETED-with-error,
    #    cand_03 has corrupt audio -> cand_01 is preserved, cand_02 & cand_03 are failed
    post_idx = 0

    def partial_urlopen(req: Any, timeout: float = 0.0) -> _FakeHttpResponse:
        nonlocal post_idx
        del timeout
        if req.get_method() == "POST":
            post_idx += 1
            return _FakeHttpResponse(json.dumps({"request_id": f"r_{post_idx}"}).encode())
        if req.full_url.endswith("/status"):
            return _FakeHttpResponse(json.dumps({"status": "COMPLETED"}).encode())
        if req.full_url.endswith("/requests/r_1"):
            return _FakeHttpResponse(
                json.dumps({"audio": {"url": "https://cdn.fal.media/ok.wav"}}).encode()
            )
        if req.full_url.endswith("/requests/r_2"):
            return _FakeHttpResponse(
                json.dumps({"status": "FAILED", "error": "provider error"}).encode()
            )
        if req.full_url.endswith("/requests/r_3"):
            return _FakeHttpResponse(
                json.dumps({"audio": {"url": "https://cdn.fal.media/corrupt.wav"}}).encode()
            )
        if req.full_url.endswith("/ok.wav"):
            return _FakeHttpResponse(wav_bytes, content_type="audio/wav")
        if req.full_url.endswith("/corrupt.wav"):
            return _FakeHttpResponse(b"not-valid-audio", content_type="audio/wav")
        raise AssertionError(f"Unexpected URL: {req.full_url}")

    gen_partial = FalMusicGenerator(api_key=secret, urlopen_fn=partial_urlopen)
    partial_res = gen_partial.generate_candidates(
        _make_request(tmp_path / "partial", candidate_count=3)
    )
    assert [c.status for c in partial_res.candidates] == ["succeeded", "failed", "failed"]
    assert partial_res.candidates[0].validation_status == "valid"
    assert partial_res.candidates[0].audio_path.exists()
    assert "provider error" in (partial_res.candidates[1].error or "")
    assert partial_res.candidates[2].validation_status == "invalid"

    # 5. Missing/malformed audio URL raises PermanentTaskError (when all fail -> valid_count==0)
    def bad_url(req: Any, timeout: float = 0.0) -> _FakeHttpResponse:
        del timeout
        if req.get_method() == "POST":
            return _FakeHttpResponse(json.dumps({"request_id": "r_bad"}).encode())
        if req.full_url.endswith("/status"):
            return _FakeHttpResponse(json.dumps({"status": "COMPLETED"}).encode())
        return _FakeHttpResponse(json.dumps({"audio": {"url": "ftp://bad"}}).encode())

    gen_bad_url = FalMusicGenerator(api_key=secret, urlopen_fn=bad_url)
    res_bad = gen_bad_url.generate_candidates(_make_request(tmp_path / "badurl", candidate_count=1))
    assert res_bad.candidates[0].status == "failed"
    assert "invalid audio download URL" in (res_bad.candidates[0].error or "")

    # 6. Direct audio validator rejects empty file
    empty_wav = tmp_path / "empty.wav"
    empty_wav.write_bytes(b"")
    with pytest.raises(ValueError, match="empty"):
        validate_audio_file_ffmpeg(empty_wav)


def test_music_wiring_defaults_credentials_and_fingerprint_invalidation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("HERITAGE_SHORT_MUSIC_PROVIDER", raising=False)
    monkeypatch.delenv("HERITAGE_SHORT_MUSIC_API_KEY", raising=False)
    monkeypatch.delenv("HERITAGE_SHORT_VIDEO_API_KEY", raising=False)
    monkeypatch.delenv("FAL_KEY", raising=False)

    # Default remains MockMusicGenerator
    services_mock = build_services(tmp_path)
    assert isinstance(services_mock.music_runner.music_generator, MockMusicGenerator)

    sb = Storyboard.model_validate(
        json.loads(Path("tests/fixtures/storyboard_valid.json").read_text(encoding="utf-8"))
    )
    fp_mock = next(
        d.fingerprint
        for d in services_mock.workflow_engine.build_dry_run(sb).decisions
        if d.task_id == "global.generate_music_candidates"
    )

    # Setting HERITAGE_SHORT_VIDEO_API_KEY alone must NOT satisfy music credentials
    monkeypatch.setenv("HERITAGE_SHORT_MUSIC_PROVIDER", "fal")
    monkeypatch.setenv("HERITAGE_SHORT_VIDEO_API_KEY", "video_only_key")
    with pytest.raises(ValueError, match="HERITAGE_SHORT_MUSIC_API_KEY or FAL_KEY"):
        build_services(tmp_path)

    # FAL_KEY works as shared fallback and changes fingerprint
    monkeypatch.setenv("FAL_KEY", "shared_fal_key")
    services_fal = build_services(tmp_path)
    assert isinstance(services_fal.music_runner.music_generator, FalMusicGenerator)
    fp_fal = next(
        d.fingerprint
        for d in services_fal.workflow_engine.build_dry_run(sb).decisions
        if d.task_id == "global.generate_music_candidates"
    )
    assert fp_fal != fp_mock

    # HERITAGE_SHORT_MUSIC_API_KEY takes precedence and model_id change invalidates cache
    monkeypatch.setenv("HERITAGE_SHORT_MUSIC_API_KEY", "music_specific_key")
    monkeypatch.setenv("HERITAGE_SHORT_MUSIC_MODEL_ID", "fal-ai/ace-step/custom")
    services_fal2 = build_services(tmp_path)
    assert services_fal2.settings.resolve_music_api_key() == "music_specific_key"
    fp_fal2 = next(
        d.fingerprint
        for d in services_fal2.workflow_engine.build_dry_run(sb).decisions
        if d.task_id == "global.generate_music_candidates"
    )
    assert fp_fal2 != fp_fal

    # Unknown provider fails clearly
    monkeypatch.setenv("HERITAGE_SHORT_MUSIC_PROVIDER", "invalid_music_provider")
    with pytest.raises(ValueError):
        Settings()
