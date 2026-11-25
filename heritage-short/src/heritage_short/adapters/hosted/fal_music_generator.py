from __future__ import annotations

import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from heritage_short.adapters.ffmpeg.audio_validation import (
    convert_audio_to_wav,
    validate_audio_file_ffmpeg,
)
from heritage_short.adapters.hosted._fal_queue import FalQueueClient
from heritage_short.application.ports.workflow_engine import (
    PermanentTaskError,
    TransientTaskError,
)
from heritage_short.ports.music_generator import (
    MusicCandidateResult,
    MusicGenerationRequest,
    MusicGenerationResult,
    MusicGeneratorPort,
)

FAL_ACE_STEP_USD_PER_SEC = 0.0002
_DEFAULT_ACE_STEP_STEPS = 27
_CONTENT_TYPE_TO_EXT = {
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/flac": "flac",
    "audio/ogg": "ogg",
    "audio/mp4": "m4a",
    "audio/aac": "aac",
}
_ALLOWED_AUDIO_EXTS = frozenset({"wav", "mp3", "flac", "ogg", "m4a", "aac"})


def _build_music_tags(request: MusicGenerationRequest) -> str:
    parts: list[str] = ["instrumental"]
    for raw in (request.mood, request.style):
        cleaned = raw.strip()
        if cleaned:
            parts.append(cleaned)
    for inst in request.instruments:
        cleaned = inst.strip()
        if cleaned:
            parts.append(cleaned)
    if request.tempo_bpm is not None:
        parts.append(f"{request.tempo_bpm} bpm")
    if request.key and request.key.strip():
        parts.append(f"key of {request.key.strip()}")
    for _shot_id, cue in request.shot_music_cues:
        cleaned = cue.strip()
        if cleaned:
            parts.append(cleaned)

    deduped: list[str] = []
    seen: set[str] = set()
    for part in parts:
        lowered = part.lower()
        if lowered not in seen:
            seen.add(lowered)
            deduped.append(part)
    return ", ".join(deduped)


def _detect_audio_extension(
    audio_url: str,
    *,
    result_content_type: str | None = None,
    http_content_type: str | None = None,
    file_header: bytes = b"",
) -> str:
    for ct in (http_content_type, result_content_type):
        if ct and ct.lower() in _CONTENT_TYPE_TO_EXT:
            return _CONTENT_TYPE_TO_EXT[ct.lower()]
    parsed_path = urllib.parse.urlparse(audio_url).path
    suffix = Path(parsed_path).suffix.lstrip(".").lower()
    if suffix in _ALLOWED_AUDIO_EXTS:
        return suffix
    if file_header.startswith(b"RIFF") and file_header[8:12] == b"WAVE":
        return "wav"
    if file_header.startswith(b"fLaC"):
        return "flac"
    if file_header.startswith(b"OggS"):
        return "ogg"
    if file_header.startswith(b"ID3") or file_header[:2] in (b"\xff\xfb", b"\xff\xf3"):
        return "mp3"
    return "bin"


class FalMusicGenerator(MusicGeneratorPort):
    """Hosted AI instrumental music generator using fal.ai Queue REST API (fal-ai/ace-step)."""

    def __init__(
        self,
        *,
        api_key: str,
        model_id: str = "fal-ai/ace-step",
        queue_base_url: str = "https://queue.fal.run",
        poll_interval_sec: float = 2.0,
        timeout_sec: float = 180.0,
        request_timeout_sec: float = 60.0,
        number_of_steps: int = _DEFAULT_ACE_STEP_STEPS,
        usd_per_sec: float = FAL_ACE_STEP_USD_PER_SEC,
        ffmpeg_bin: str | None = None,
        urlopen_fn: Callable[..., Any] = urllib.request.urlopen,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        if number_of_steps < 1:
            raise ValueError("number_of_steps must be >= 1.")
        if usd_per_sec < 0:
            raise ValueError("usd_per_sec must be >= 0.")

        self.model_id = model_id.strip("/")
        self.number_of_steps = number_of_steps
        self.usd_per_sec = usd_per_sec
        self.ffmpeg_bin = ffmpeg_bin
        self._monotonic = monotonic_fn
        self._client = FalQueueClient(
            api_key=api_key,
            queue_base_url=queue_base_url,
            poll_interval_sec=poll_interval_sec,
            timeout_sec=timeout_sec,
            request_timeout_sec=request_timeout_sec,
            urlopen_fn=urlopen_fn,
            sleep_fn=sleep_fn,
            monotonic_fn=monotonic_fn,
        )

    def __repr__(self) -> str:
        return (
            f"FalMusicGenerator(model_id={self.model_id!r}, "
            f"queue_base_url={self._client.queue_base_url!r})"
        )

    def generate_candidates(self, request: MusicGenerationRequest) -> MusicGenerationResult:
        if request.mode != "instrumental":
            raise PermanentTaskError(
                f"Music mode '{request.mode}' is not supported; "
                "only 'instrumental' mode is supported."
            )
        if request.target_duration_sec <= 0:
            raise PermanentTaskError("Music target_duration_sec must be positive.")
        if request.candidate_count < 1:
            raise PermanentTaskError("Music candidate_count must be >= 1.")

        request.output_dir.mkdir(parents=True, exist_ok=True)
        overall_start = self._monotonic()
        tags = _build_music_tags(request)
        cost_basis = f"estimated-per-second-{self.usd_per_sec:.4f}-usd-ace-step"

        candidates: list[MusicCandidateResult] = []
        valid_count = 0
        first_transient: TransientTaskError | None = None

        for idx in range(request.candidate_count):
            cand_id = f"cand_{idx + 1:02d}"
            cand_seed = (request.seed + idx) if request.seed is not None else None
            cand_start = self._monotonic()
            payload: dict[str, Any] = {
                "tags": tags,
                "lyrics": "[inst]",
                "duration": round(float(request.target_duration_sec), 3),
                "number_of_steps": self.number_of_steps,
            }
            if cand_seed is not None:
                payload["seed"] = cand_seed

            try:
                cand_result = self._generate_single_candidate(
                    cand_id=cand_id,
                    cand_seed=cand_seed,
                    payload=payload,
                    request=request,
                    cost_basis=cost_basis,
                    cand_start=cand_start,
                )
                candidates.append(cand_result)
                valid_count += 1
            except TransientTaskError as exc:
                if valid_count == 0 and first_transient is None:
                    first_transient = exc
                candidates.append(
                    MusicCandidateResult(
                        candidate_id=cand_id,
                        audio_path=request.output_dir / f"{cand_id}.wav",
                        audio_format="wav",
                        duration_sec=0.0,
                        sample_rate=0,
                        channels=0,
                        seed=cand_seed,
                        provider="fal",
                        model=self.model_id,
                        revision=None,
                        parameters={
                            "mode": request.mode,
                            "tags": tags,
                            "lyrics": "[inst]",
                            "requested_duration_sec": request.target_duration_sec,
                            "number_of_steps": self.number_of_steps,
                        },
                        status="failed",
                        validation_status="invalid",
                        error=self._client.redact(str(exc)),
                        limitations=("candidate_generation_failed",),
                    )
                )
            except (PermanentTaskError, ValueError) as exc:
                candidates.append(
                    MusicCandidateResult(
                        candidate_id=cand_id,
                        audio_path=request.output_dir / f"{cand_id}.wav",
                        audio_format="wav",
                        duration_sec=0.0,
                        sample_rate=0,
                        channels=0,
                        seed=cand_seed,
                        provider="fal",
                        model=self.model_id,
                        revision=None,
                        parameters={
                            "mode": request.mode,
                            "tags": tags,
                            "lyrics": "[inst]",
                            "requested_duration_sec": request.target_duration_sec,
                            "number_of_steps": self.number_of_steps,
                        },
                        status="failed",
                        validation_status="invalid",
                        error=self._client.redact(str(exc)),
                        limitations=("candidate_generation_failed",),
                    )
                )

        if valid_count == 0 and first_transient is not None:
            raise first_transient

        total_latency_ms = max(0, round((self._monotonic() - overall_start) * 1000))
        return MusicGenerationResult(
            candidates=tuple(candidates),
            provider="fal",
            model=self.model_id,
            revision=None,
            latency_ms=total_latency_ms,
            cost_basis=cost_basis,
        )

    def _generate_single_candidate(
        self,
        *,
        cand_id: str,
        cand_seed: int | None,
        payload: dict[str, Any],
        request: MusicGenerationRequest,
        cost_basis: str,
        cand_start: float,
    ) -> MusicCandidateResult:
        request_id, result_data = self._client.submit_and_wait(
            model_id=self.model_id,
            payload=payload,
            subject_label=f"music candidate '{cand_id}'",
        )
        audio_obj = result_data.get("audio")
        if (
            not isinstance(audio_obj, dict)
            or not isinstance(audio_obj.get("url"), str)
            or not audio_obj["url"].strip()
        ):
            raise PermanentTaskError(
                f"fal.ai result for '{cand_id}' did not include a valid audio.url."
            )
        audio_url = audio_obj["url"].strip()
        result_ct = (
            str(audio_obj.get("content_type")).strip()
            if audio_obj.get("content_type")
            else None
        )

        probe_path = request.output_dir / f".{cand_id}.download"
        http_ct = self._client.download_file(audio_url, probe_path, kind="audio")
        header_bytes = probe_path.read_bytes()[:16] if probe_path.exists() else b""
        ext = _detect_audio_extension(
            audio_url,
            result_content_type=result_ct,
            http_content_type=http_ct,
            file_header=header_bytes,
        )
        downloaded_path = request.output_dir / f"{cand_id}.{ext}"
        probe_path.replace(downloaded_path)

        validated = validate_audio_file_ffmpeg(
            downloaded_path,
            ffmpeg_bin=self.ffmpeg_bin,
        )

        limitations: list[str] = []
        tolerance = max(5.0, request.target_duration_sec * 0.5)
        if abs(validated.duration_sec - request.target_duration_sec) > tolerance:
            limitations.append(
                f"duration_deviation_requested_{request.target_duration_sec:.2f}s"
                f"_actual_{validated.duration_sec:.2f}s"
            )

        final_path = downloaded_path
        final_meta = validated
        original_path: Path | None = None
        if ext != "wav":
            original_path = request.output_dir / f"{cand_id}.orig.{ext}"
            downloaded_path.replace(original_path)
            wav_path = request.output_dir / f"{cand_id}.wav"
            convert_audio_to_wav(original_path, wav_path, ffmpeg_bin=self.ffmpeg_bin)
            final_meta = validate_audio_file_ffmpeg(wav_path, ffmpeg_bin=self.ffmpeg_bin)
            final_path = wav_path
            limitations.append(f"converted_from_{ext}_to_wav_original_preserved")

        cand_latency_ms = max(0, round((self._monotonic() - cand_start) * 1000))
        estimated_cost_usd = round(final_meta.duration_sec * self.usd_per_sec, 6)
        raw_seed = result_data.get("seed", cand_seed)
        resolved_seed = int(raw_seed) if isinstance(raw_seed, int) else cand_seed

        raw_rev = result_data.get("revision") or result_data.get("model_version")
        revision = str(raw_rev).strip() if isinstance(raw_rev, str) and raw_rev.strip() else None

        parameters: dict[str, Any] = {
            "request_id": request_id,
            "mode": request.mode,
            "tags": payload["tags"],
            "lyrics": payload["lyrics"],
            "number_of_steps": self.number_of_steps,
            "requested_duration_sec": request.target_duration_sec,
            "actual_duration_sec": final_meta.duration_sec,
            "codec": final_meta.codec,
            "original_audio_format": validated.audio_format,
            "latency_ms": cand_latency_ms,
            "cost_basis": cost_basis,
            "estimated_cost_usd": estimated_cost_usd,
            "pricing_note": (
                f"Estimate based on published fal.ai pricing (${self.usd_per_sec:.4f}/sec), "
                "not an actual invoice."
            ),
        }
        if original_path is not None:
            parameters["original_audio_path"] = str(original_path)

        return MusicCandidateResult(
            candidate_id=cand_id,
            audio_path=final_path,
            audio_format=final_meta.audio_format,
            duration_sec=final_meta.duration_sec,
            sample_rate=final_meta.sample_rate,
            channels=final_meta.channels,
            seed=resolved_seed,
            provider="fal",
            model=self.model_id,
            revision=revision,
            parameters=parameters,
            status="succeeded",
            validation_status="valid",
            limitations=tuple(limitations),
        )

    def release(self) -> None:
        return None
