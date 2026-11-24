from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field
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

    def resolve_path(self, maybe_relative: Path, project_root: Path) -> Path:
        if maybe_relative.is_absolute():
            return maybe_relative
        return (project_root / maybe_relative).resolve()
