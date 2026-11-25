from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ProjectMetadata(BaseModel):
    project_id: str
    title: str
    language: str
    intended_audience: str
    creative_intent: str
    target_duration_sec: float = Field(gt=0)


class GlobalStyle(BaseModel):
    visual_style: str
    continuity_notes: str


class CharacterDefinition(BaseModel):
    character_id: str
    name: str
    description: str
    reference_asset: str | None = None


class Shot(BaseModel):
    shot_id: str
    sequence: int = Field(ge=1)
    intended_duration_sec: float = Field(gt=0)
    narrative_purpose: str
    visual_description: str
    image_prompt: str
    motion_prompt: str
    narration_text: str
    music_cue: str | None = None
    negative_prompt: str | None = None
    overrides: dict[str, Any] = Field(default_factory=dict)


class MusicSpec(BaseModel):
    mode: Literal["instrumental", "song"]
    mood: str
    style: str
    instruments: list[str] = Field(default_factory=list)
    tempo_bpm: int | None = Field(default=None, ge=1)
    key: str | None = None
    target_duration_sec: float = Field(gt=0)
    lyrics: str | None = None


class NarrationSettings(BaseModel):
    language: str
    voice: str
    style_instructions: str
    pronunciation_notes: str | None = None


class SubtitleLine(BaseModel):
    shot_id: str
    text: str


class SubtitleSettings(BaseModel):
    english_strategy: Literal["provided", "translate"]
    english_subtitles: list[SubtitleLine] = Field(default_factory=list)


class EndCard(BaseModel):
    text: str


class OutputFormat(BaseModel):
    name: str
    aspect_ratio: Literal["9:16", "16:9"]
    resolution: str


class OutputSettings(BaseModel):
    formats: list[OutputFormat]


class GenerationConfig(BaseModel):
    draft_mode: bool
    notes: str | None = None


class Storyboard(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str
    project: ProjectMetadata
    global_style: GlobalStyle
    characters: list[CharacterDefinition] = Field(default_factory=list)
    shots: list[Shot]
    music: MusicSpec
    narration: NarrationSettings
    subtitles: SubtitleSettings
    end_card: EndCard
    outputs: OutputSettings
    generation: GenerationConfig

    @model_validator(mode="after")
    def validate_storyboard_invariants(self) -> Storyboard:
        shot_ids = [shot.shot_id for shot in self.shots]
        if len(set(shot_ids)) != len(shot_ids):
            raise ValueError("Duplicate shot_id values are not allowed")

        sequences = [shot.sequence for shot in self.shots]
        if sequences != sorted(sequences):
            raise ValueError("Shot sequence values must be strictly non-decreasing in list order")

        if len(set(sequences)) != len(sequences):
            raise ValueError("Shot sequence values must be unique")

        subtitle_shot_ids = {line.shot_id for line in self.subtitles.english_subtitles}
        unknown_shot_ids = subtitle_shot_ids - set(shot_ids)
        if unknown_shot_ids:
            missing = ", ".join(sorted(unknown_shot_ids))
            raise ValueError(f"Subtitle references unknown shot_id values: {missing}")

        known_character_ids = {char.character_id for char in self.characters}
        for shot in self.shots:
            for key in ("character_ids", "characters"):
                if key in shot.overrides:
                    raw = shot.overrides[key]
                    if not isinstance(raw, list):
                        raise ValueError(
                            f"Shot '{shot.shot_id}' overrides.{key} must be a list of character IDs"
                        )
                    unknown_chars = [str(cid) for cid in raw if str(cid) not in known_character_ids]
                    if unknown_chars:
                        raise ValueError(
                            f"Shot '{shot.shot_id}' references unknown character_id(s): "
                            f"{', '.join(sorted(set(unknown_chars)))}"
                        )

        return self


class ArtifactMetadata(BaseModel):
    artifact_id: str
    kind: str
    shot_id: str | None = None
    planned: bool = True
    created_at: datetime
    path: Path | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class RunManifest(BaseModel):
    run_id: str
    mode: Literal["plan", "run"]
    storyboard_path: Path
    storyboard_sha256: str
    schema_version: str
    created_at: datetime
    status: Literal["created", "completed", "failed"] = "created"
    notes: str | None = None
