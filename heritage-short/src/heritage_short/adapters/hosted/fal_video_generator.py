from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any, NoReturn

from heritage_short.adapters.ffmpeg.video_validation import validate_video_file
from heritage_short.application.ports.workflow_engine import (
    PermanentTaskError,
    TransientTaskError,
)
from heritage_short.ports.video_generator import (
    VideoGenerationRequest,
    VideoGenerationResult,
    VideoGeneratorPort,
)

_IMAGE_MIME_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
_TRANSIENT_HTTP_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})
_MIN_WAN_FRAMES = 81
_MAX_WAN_FRAMES = 100
_MIN_WAN_FPS = 5
_MAX_WAN_FPS = 24
_DEFAULT_WAN_FPS = 16


def _parse_retry_after_header(headers: object) -> float | None:
    if headers is None:
        return None
    raw = None
    getter = getattr(headers, "get", None)
    if callable(getter):
        raw = getter("Retry-After")
    if raw is None:
        return None
    try:
        value = float(str(raw).strip())
    except ValueError:
        return None
    return max(0.0, value)


def _derive_aspect_ratio(width: int, height: int) -> str:
    if width <= 0 or height <= 0:
        return "auto"
    if width > height:
        return "16:9"
    if height > width:
        return "9:16"
    return "1:1"


_MIN_REPRESENTABLE_DURATION_SEC = _MIN_WAN_FRAMES / _MAX_WAN_FPS
_MAX_REPRESENTABLE_DURATION_SEC = _MAX_WAN_FRAMES / _MIN_WAN_FPS


def _compute_fps_and_frames(
    duration_sec: float,
    requested_fps: float,
) -> tuple[int, int, float, tuple[str, ...]]:
    """Select a valid (fps, num_frames) pair minimizing duration deviation."""
    target_fps = float(_DEFAULT_WAN_FPS) if requested_fps <= 0 else float(requested_fps)

    best_fps = _DEFAULT_WAN_FPS
    best_frames = _MIN_WAN_FRAMES
    best_key: tuple[float, float, int, int, int] | None = None

    for fps in range(_MIN_WAN_FPS, _MAX_WAN_FPS + 1):
        for num_frames in range(_MIN_WAN_FRAMES, _MAX_WAN_FRAMES + 1):
            expected_sec = num_frames / fps
            key = (
                round(abs(expected_sec - duration_sec), 9),
                round(abs(fps - target_fps), 9),
                0 if num_frames == _MIN_WAN_FRAMES else 1,
                abs(num_frames - _MIN_WAN_FRAMES),
                fps,
            )
            if best_key is None or key < best_key:
                best_key = key
                best_fps = fps
                best_frames = num_frames

    expected_duration_sec = round(best_frames / best_fps, 4)
    limitations: list[str] = []
    if requested_fps > 0 and best_fps != round(requested_fps):
        limitations.append(f"fps_adjusted_from_{round(requested_fps)}_to_{best_fps}")
    if duration_sec < _MIN_REPRESENTABLE_DURATION_SEC:
        limitations.append(
            f"duration_clamped_to_provider_minimum_{expected_duration_sec:.4f}s"
            f"_for_requested_{duration_sec:.4f}s"
        )
    elif duration_sec > _MAX_REPRESENTABLE_DURATION_SEC:
        limitations.append(
            f"duration_clamped_to_provider_maximum_{expected_duration_sec:.4f}s"
            f"_for_requested_{duration_sec:.4f}s"
        )
    return best_fps, best_frames, expected_duration_sec, tuple(limitations)


def _estimate_wan_i2v_cost(resolution: str, num_frames: int) -> tuple[float, str]:
    base_usd = 0.20 if resolution == "480p" else 0.40
    if num_frames > _MIN_WAN_FRAMES:
        estimated_usd = round(base_usd * 1.25, 2)
        cost_basis = (
            f"estimated-per-video-{estimated_usd:.2f}-usd-{resolution}-gt81f-1.25x"
        )
        return estimated_usd, cost_basis
    return base_usd, f"estimated-per-video-{base_usd:.2f}-usd-{resolution}-81f"


class FalVideoGenerator(VideoGeneratorPort):
    """Hosted image-to-video adapter using the fal.ai Queue REST API (Wan 2.1)."""

    def __init__(
        self,
        *,
        api_key: str,
        model_id: str = "fal-ai/wan-i2v",
        queue_base_url: str = "https://queue.fal.run",
        poll_interval_sec: float = 3.0,
        timeout_sec: float = 300.0,
        request_timeout_sec: float = 60.0,
        ffmpeg_bin: str | None = None,
        urlopen_fn: Callable[..., Any] = urllib.request.urlopen,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        cleaned_key = api_key.strip()
        if not cleaned_key:
            raise ValueError("fal.ai API key must not be empty.")
        if poll_interval_sec <= 0:
            raise ValueError("poll_interval_sec must be > 0.")
        if timeout_sec <= 0:
            raise ValueError("timeout_sec must be > 0.")

        self._api_key = cleaned_key
        self.model_id = model_id.strip("/")
        self.queue_base_url = queue_base_url.rstrip("/")
        self.poll_interval_sec = poll_interval_sec
        self.timeout_sec = timeout_sec
        self.request_timeout_sec = request_timeout_sec
        self.ffmpeg_bin = ffmpeg_bin
        self._urlopen = urlopen_fn
        self._sleep = sleep_fn
        self._monotonic = monotonic_fn

    def __repr__(self) -> str:
        return (
            f"FalVideoGenerator(model_id={self.model_id!r}, "
            f"queue_base_url={self.queue_base_url!r})"
        )

    def generate_video(self, request: VideoGenerationRequest) -> VideoGenerationResult:
        if (
            request.keyframe_image is None
            or not request.keyframe_image.exists()
            or not request.keyframe_image.is_file()
        ):
            raise PermanentTaskError(
                f"Keyframe image file is missing for shot '{request.shot_id}': "
                f"{request.keyframe_image}"
            )
        if request.duration_sec <= 0:
            raise PermanentTaskError("Video duration_sec must be positive.")

        started_at = self._monotonic()
        resolution = "480p" if request.draft_mode else "720p"
        fps_int, num_frames, expected_generated_duration_sec, clamping_notes = (
            _compute_fps_and_frames(
                request.duration_sec,
                request.fps,
            )
        )
        limitations = list(clamping_notes)
        aspect_ratio = _derive_aspect_ratio(request.width, request.height)
        prompt_text = (
            request.motion_prompt.strip()
            if request.motion_prompt and request.motion_prompt.strip()
            else request.prompt.strip()
        )
        if not prompt_text:
            raise PermanentTaskError(
                f"Video generation requires a motion_prompt or prompt for shot '{request.shot_id}'."
            )

        payload: dict[str, Any] = {
            "image_url": self._encode_image_data_uri(request.keyframe_image),
            "prompt": prompt_text,
            "resolution": resolution,
            "num_frames": num_frames,
            "frames_per_second": fps_int,
            "aspect_ratio": aspect_ratio,
        }
        if request.negative_prompt and request.negative_prompt.strip():
            limitations.append("negative_prompt_not_supported_by_fal_wan_i2v")
        if request.seed is not None:
            payload["seed"] = request.seed

        submit_url = f"{self.queue_base_url}/{self.model_id}"
        submit_data = self._request_json("POST", submit_url, payload=payload)
        request_id = str(submit_data.get("request_id") or "").strip()
        if not request_id:
            raise PermanentTaskError("fal.ai queue response did not include a request_id.")

        status_url = str(
            submit_data.get("status_url") or f"{submit_url}/requests/{request_id}/status"
        )
        response_url = str(
            submit_data.get("response_url") or f"{submit_url}/requests/{request_id}"
        )

        self._poll_until_completed(
            shot_id=request.shot_id,
            status_url=status_url,
            started_at=started_at,
        )

        result_data = self._request_json("GET", response_url)
        self._raise_if_result_error(result_data, shot_id=request.shot_id)
        video_obj = result_data.get("video")
        if (
            not isinstance(video_obj, dict)
            or not isinstance(video_obj.get("url"), str)
            or not video_obj["url"].strip()
        ):
            raise PermanentTaskError(
                f"fal.ai result for shot '{request.shot_id}' did not include a valid video.url."
            )
        video_url = video_obj["url"].strip()

        self._download_video(video_url, request.output_path)
        try:
            validated = validate_video_file(request.output_path, ffmpeg_bin=self.ffmpeg_bin)
        except ValueError as exc:
            raise PermanentTaskError(str(exc)) from exc

        latency_ms = max(0, round((self._monotonic() - started_at) * 1000))
        estimated_cost_usd, cost_basis = _estimate_wan_i2v_cost(resolution, num_frames)
        raw_seed = result_data.get("seed", request.seed)
        resolved_seed = int(raw_seed) if isinstance(raw_seed, int) else request.seed

        timings = result_data.get("timings")
        provider_inference_time_sec: float | None = None
        if isinstance(timings, dict) and isinstance(timings.get("inference"), int | float):
            provider_inference_time_sec = float(timings["inference"])
        elif isinstance(result_data.get("inference_time"), int | float):
            provider_inference_time_sec = float(result_data["inference_time"])

        return VideoGenerationResult(
            shot_id=request.shot_id,
            video_path=request.output_path,
            width=validated.width,
            height=validated.height,
            seed=resolved_seed,
            provider="fal",
            model=self.model_id,
            revision="queue-v1",
            device="remote-api",
            latency_ms=latency_ms,
            parameters={
                "request_id": request_id,
                "resolution": resolution,
                "num_frames": num_frames,
                "frames_per_second": fps_int,
                "aspect_ratio": aspect_ratio,
                "prompt": prompt_text,
                "negative_prompt_requested": bool(
                    request.negative_prompt and request.negative_prompt.strip()
                ),
                "draft_mode": request.draft_mode,
                "requested_duration_sec": request.duration_sec,
                "expected_generated_duration_sec": expected_generated_duration_sec,
                "actual_duration_sec": validated.duration_sec,
                "provider_inference_time_sec": provider_inference_time_sec,
                "estimated_cost_usd": estimated_cost_usd,
                "pricing_note": (
                    "Estimate based on documented fal.ai pricing, not an actual invoice."
                ),
                "codec": validated.codec,
            },
            cost_basis=cost_basis,
            limitations=tuple(limitations),
            fps=validated.fps if validated.fps is not None else float(fps_int),
            duration_sec=validated.duration_sec,
        )

    def release(self) -> None:
        return None

    def _encode_image_data_uri(self, image_path: Path) -> str:
        mime_type = _IMAGE_MIME_TYPES.get(image_path.suffix.lower())
        if mime_type is None:
            raise PermanentTaskError(
                f"Unsupported keyframe image format '{image_path.suffix}' for '{image_path.name}'."
            )
        encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
        return f"data:{mime_type};base64,{encoded}"

    def _poll_until_completed(
        self,
        *,
        shot_id: str,
        status_url: str,
        started_at: float,
    ) -> None:
        while True:
            status_data = self._request_json("GET", status_url)
            status = str(status_data.get("status") or "").upper()
            if status == "COMPLETED":
                return
            if status in {"FAILED", "ERROR", "CANCELLED"}:
                detail = self._redact(str(status_data.get("error") or status_data))
                raise PermanentTaskError(
                    f"fal.ai video generation failed for shot '{shot_id}' "
                    f"(status={status}): {detail}"
                )
            elapsed = self._monotonic() - started_at
            if elapsed >= self.timeout_sec:
                raise TransientTaskError(
                    f"fal.ai polling timed out after {self.timeout_sec:.1f}s "
                    f"for shot '{shot_id}'."
                )
            self._sleep(self.poll_interval_sec)

    def _request_json(
        self,
        method: str,
        url: str,
        *,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {
            "Authorization": f"Key {self._api_key}",
            "Accept": "application/json",
        }
        if body is not None:
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with self._urlopen(req, timeout=self.request_timeout_sec) as resp:
                raw_text = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            self._raise_mapped_http_error(exc)
        except urllib.error.URLError as exc:
            raise TransientTaskError(
                f"fal.ai network error: {self._redact(str(exc.reason))}"
            ) from exc
        except (TimeoutError, OSError) as exc:
            raise TransientTaskError(
                f"fal.ai request timeout or I/O error: {self._redact(str(exc))}"
            ) from exc

        try:
            parsed = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise PermanentTaskError("fal.ai returned invalid JSON response.") from exc
        if not isinstance(parsed, dict):
            raise PermanentTaskError("fal.ai returned unexpected non-object JSON response.")
        return parsed

    def _download_video(self, video_url: str, output_path: Path) -> None:
        if not (video_url.startswith("https://") or video_url.startswith("http://")):
            raise PermanentTaskError("fal.ai returned an invalid video download URL scheme.")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = output_path.with_suffix(".tmp.mp4")
        req = urllib.request.Request(video_url, method="GET")
        try:
            with self._urlopen(req, timeout=self.request_timeout_sec) as resp:
                data = resp.read()
        except urllib.error.HTTPError as exc:
            self._raise_mapped_http_error(exc)
        except urllib.error.URLError as exc:
            raise TransientTaskError(
                f"fal.ai video download error: {self._redact(str(exc.reason))}"
            ) from exc
        except (TimeoutError, OSError) as exc:
            raise TransientTaskError(
                f"fal.ai video download timeout: {self._redact(str(exc))}"
            ) from exc

        temp_path.write_bytes(data)
        temp_path.replace(output_path)

    def _raise_mapped_http_error(self, exc: urllib.error.HTTPError) -> NoReturn:
        status = int(exc.code)
        retry_after = _parse_retry_after_header(exc.headers)
        detail = ""
        try:
            raw_body = exc.read().decode("utf-8", errors="replace")
            detail = self._redact(raw_body[:300])
        except Exception:
            detail = ""

        if status in _TRANSIENT_HTTP_STATUS_CODES:
            raise TransientTaskError(
                f"fal.ai transient HTTP {status}: {detail}".strip(),
                retry_after_sec=retry_after,
            ) from exc

        raise PermanentTaskError(
            f"fal.ai HTTP {status} error: {detail}".strip()
        ) from exc

    def _raise_if_result_error(self, result_data: dict[str, Any], *, shot_id: str) -> None:
        status = str(result_data.get("status") or "").upper()
        if status in {"FAILED", "ERROR", "CANCELLED"} or result_data.get("error") is not None:
            detail = self._redact(
                str(result_data.get("error") or result_data.get("detail") or result_data)
            )
            raise PermanentTaskError(
                f"fal.ai completed with provider error for shot '{shot_id}': {detail}"
            )
        if isinstance(result_data.get("detail"), str) and "video" not in result_data:
            detail = self._redact(result_data["detail"])
            raise PermanentTaskError(
                f"fal.ai completed with provider error for shot '{shot_id}': {detail}"
            )

    def _redact(self, text: str) -> str:
        if not text:
            return text
        return text.replace(self._api_key, "[REDACTED]")
