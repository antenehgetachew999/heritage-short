from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="HERITAGE_SHORT_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    runtime_dir: Path = Field(default=Path("pipeline-data"))
    runs_jsonl: Path = Field(default=Path("runs.jsonl"))
    schema_path: Path = Field(default=Path("schema/storyboard.schema.json"))
    ffmpeg_bin: str | None = Field(default=None)
    speech_provider: Literal["mock", "local"] = Field(default="mock")
    local_tts_cache_dir: Path = Field(default=Path("pipeline-data/model-cache"))
    local_tts_device: Literal["auto", "cpu", "mps"] = Field(default="auto")
    local_tts_amharic_model_id: str = Field(default="facebook/mms-tts-amh")
    local_tts_english_model_id: str = Field(default="hexgrad/Kokoro-82M")
    local_tts_english_voice: str = Field(default="af_heart")
    local_tts_english_lang_code: str = Field(default="a")
    workflow_max_concurrency: int = Field(default=2, ge=1)
    workflow_retry_max_attempts: int = Field(default=3, ge=1)
    workflow_retry_base_delay_sec: float = Field(default=0.5, ge=0.0)
    workflow_retry_max_delay_sec: float = Field(default=30.0, ge=0.0)
    image_provider: Literal["mock", "local"] = Field(default="mock")
    image_model_id: str = Field(default="stable-diffusion-v1-5/stable-diffusion-v1-5")
    image_model_revision: str = Field(default="451f4fe16113bff5a5d2269ed5ad43b0592e9a14")
    image_device: Literal["auto", "mps", "cuda", "cpu"] = Field(default="auto")
    image_cache_dir: Path = Field(default=Path("pipeline-data/model-cache"))
    image_width: int = Field(default=512, ge=64)
    image_height: int = Field(default=512, ge=64)
    image_inference_steps: int = Field(default=25, ge=1)
    image_guidance_scale: float = Field(default=7.5, ge=0.0)
    image_default_seed: int | None = Field(default=42)
    image_default_negative_prompt: str | None = Field(default=None)
    image_conditioning_mode: Literal["none", "reference_adain"] = Field(default="none")
    image_reference_style_fidelity: float = Field(default=0.5, ge=0.0, le=1.0)
    image_conditioning_fallback: Literal["text_only", "fail"] = Field(default="fail")
    music_provider: Literal["mock", "local", "procedural", "fal"] = Field(default="mock")
    music_model_id: str = Field(default="fal-ai/ace-step")
    music_assets_dir: Path | None = Field(default=None)
    music_api_key: str | None = Field(default=None, repr=False)
    music_poll_interval_sec: float = Field(default=2.0, gt=0.0)
    music_timeout_sec: float = Field(default=180.0, gt=0.0)
    music_candidate_count: int = Field(default=3, ge=1, le=10)
    music_default_seed: int | None = Field(default=42)
    music_volume: float = Field(default=0.35, ge=0.0, le=2.0)
    music_fade_in_sec: float = Field(default=0.5, ge=0.0)
    music_fade_out_sec: float = Field(default=1.0, ge=0.0)
    audio_target_lufs: float = Field(default=-16.0, ge=-30.0, le=-5.0)
    audio_max_true_peak_dbtp: float = Field(default=-1.0, ge=-6.0, le=0.0)
    audio_loudness_tolerance_lu: float = Field(default=2.0, gt=0.0, le=10.0)
    export_framing_mode: Literal["crop", "pad"] = Field(default="crop")
    export_end_card_duration_sec: float = Field(default=3.0, ge=0.5, le=10.0)
    subtitle_max_cps: float = Field(default=20.0, gt=0.0)
    subtitle_max_line_length: int = Field(default=42, ge=10)
    subtitle_max_lines_per_cue: int = Field(default=2, ge=1)
    subtitle_min_cue_duration_sec: float = Field(default=0.5, gt=0.0)
    subtitle_max_cue_duration_sec: float = Field(default=12.0, gt=0.0)
    video_provider: Literal["mock", "local", "fal"] = Field(default="mock")
    video_model_id: str = Field(default="fal-ai/wan-i2v")
    video_api_key: str | None = Field(default=None, repr=False)
    video_poll_interval_sec: float = Field(default=3.0, gt=0.0)
    video_timeout_sec: float = Field(default=300.0, gt=0.0)
    video_camera_motion: str | None = Field(default=None)
    video_fade_duration_sec: float = Field(default=0.0, ge=0.0, le=2.0)

    def resolve_video_api_key(self) -> str | None:
        if self.video_api_key is not None and self.video_api_key.strip():
            return self.video_api_key.strip()
        fal_key = os.environ.get("FAL_KEY")
        if fal_key is not None and fal_key.strip():
            return fal_key.strip()
        return None

    def resolve_music_api_key(self) -> str | None:
        if self.music_api_key is not None and self.music_api_key.strip():
            return self.music_api_key.strip()
        fal_key = os.environ.get("FAL_KEY")
        if fal_key is not None and fal_key.strip():
            return fal_key.strip()
        return None

    @field_validator("image_width", "image_height")
    @classmethod
    def _validate_image_dimensions_multiple_of_8(cls, value: int) -> int:
        if value % 8 != 0:
            raise ValueError(
                f"Image dimension {value} must be a multiple of 8 for Stable Diffusion 1.5."
            )
        return value

    def resolve_path(self, maybe_relative: Path, project_root: Path) -> Path:
        if maybe_relative.is_absolute():
            return maybe_relative
        return (project_root / maybe_relative).resolve()
