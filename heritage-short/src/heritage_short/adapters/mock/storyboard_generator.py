from __future__ import annotations

import re
from hashlib import sha256

from heritage_short.ports.storyboard_generator import (
    StoryboardGenerationRequest,
    StoryboardGenerationResult,
    StoryboardGeneratorPort,
)


class MockStoryboardGenerator(StoryboardGeneratorPort):
    """Deterministic offline storyboard generator for Phase 1A."""

    def generate_draft(self, request: StoryboardGenerationRequest) -> StoryboardGenerationResult:
        normalized = " ".join(request.story_input.split())
        if not normalized:
            raise ValueError("story_input must not be empty")

        digest = sha256(normalized.encode("utf-8")).hexdigest()
        project_suffix = digest[:8]
        title = self._title_from_story(normalized)
        line_one, line_two = self._narration_lines(normalized)

        payload = {
            "schema_version": "1.0.0",
            "project": {
                "project_id": f"draft_{project_suffix}",
                "title": title,
                "language": request.language,
                "intended_audience": "family",
                "creative_intent": "Generated draft from offline mock storyboard adapter.",
                "target_duration_sec": 60,
            },
            "global_style": {
                "visual_style": "warm documentary realism",
                "continuity_notes": "keep character appearance and palette consistent",
            },
            "characters": [
                {
                    "character_id": "char_main",
                    "name": "Main subject",
                    "description": "Primary subject of the story",
                    "reference_asset": None,
                }
            ],
            "shots": [
                {
                    "shot_id": "shot_001",
                    "sequence": 1,
                    "intended_duration_sec": 12,
                    "narrative_purpose": "introduction",
                    "visual_description": "establishing view of the setting",
                    "image_prompt": "warm cinematic wide shot of a meaningful place",
                    "motion_prompt": "slow push in",
                    "narration_text": line_one,
                    "music_cue": "soft piano",
                    "negative_prompt": None,
                    "overrides": {},
                },
                {
                    "shot_id": "shot_002",
                    "sequence": 2,
                    "intended_duration_sec": 12,
                    "narrative_purpose": "personal detail",
                    "visual_description": "close-up detail that conveys memory",
                    "image_prompt": "cinematic close-up with natural light",
                    "motion_prompt": "subtle lateral move",
                    "narration_text": line_two,
                    "music_cue": "gentle strings",
                    "negative_prompt": None,
                    "overrides": {},
                },
            ],
            "music": {
                "mode": "instrumental",
                "mood": "reflective",
                "style": "acoustic",
                "instruments": ["piano", "strings"],
                "tempo_bpm": 78,
                "key": "C",
                "target_duration_sec": 60,
                "lyrics": None,
            },
            "narration": {
                "language": request.language,
                "voice": "mock_voice_en_1",
                "style_instructions": "warm and clear",
                "pronunciation_notes": None,
            },
            "subtitles": {
                "english_strategy": "provided",
                "english_subtitles": [
                    {"shot_id": "shot_001", "text": line_one},
                    {"shot_id": "shot_002", "text": line_two},
                ],
            },
            "end_card": {"text": "This film was created with AI-assisted tools."},
            "outputs": {
                "formats": [
                    {"name": "vertical", "aspect_ratio": "9:16", "resolution": "1080x1920"},
                    {
                        "name": "horizontal",
                        "aspect_ratio": "16:9",
                        "resolution": "1920x1080",
                    },
                ]
            },
            "generation": {
                "draft_mode": True,
                "notes": f"mock storyboard draft; source hash={project_suffix}",
            },
        }

        return StoryboardGenerationResult(
            storyboard_payload=payload,
            provider="mock",
            model="mock-storyboard-v1",
            operation="generate_storyboard_draft",
            prompt_version="phase1a.mock.v1",
            parameters={"language": request.language, "template": "two-shot"},
            latency_ms=0,
            cost_basis="not-applicable",
        )

    @staticmethod
    def _title_from_story(story_input: str) -> str:
        words = re.findall(r"[A-Za-z0-9']+", story_input)
        if not words:
            return "Generated Heritage Story"
        title_words = [part.capitalize() for part in words[:4]]
        return " ".join(title_words)

    @staticmethod
    def _narration_lines(story_input: str) -> tuple[str, str]:
        parts = [part.strip() for part in re.split(r"[.!?]", story_input) if part.strip()]
        if not parts:
            return (
                "A cherished memory opens this story.",
                "The memory lives on through everyday details.",
            )
        first = parts[0]
        second = parts[1] if len(parts) > 1 else f"{parts[0]} and its meaning endures"
        return (first, second)
