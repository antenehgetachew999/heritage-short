from __future__ import annotations

import re

from heritage_short.domain.models import CharacterDefinition, Shot, Storyboard

STYLE_REFERENCE_TASK_ID = "global.prepare_reference_sheet"
STYLE_REFERENCE_ID = "style:global"


def character_reference_task_id(character_id: str) -> str:
    """Return the canonical workflow task_id for a character reference sheet."""
    return f"character.{character_id}.prepare_reference_sheet"


def parse_character_id_from_task_id(task_id: str) -> str | None:
    """Extract character_id from a character reference task_id, or None if not one."""
    prefix = "character."
    suffix = ".prepare_reference_sheet"
    if task_id.startswith(prefix) and task_id.endswith(suffix):
        inner = task_id[len(prefix) : -len(suffix)]
        return inner or None
    return None


def _extract_explicit_character_ids(shot: Shot) -> list[str] | None:
    for key in ("character_ids", "characters"):
        if key in shot.overrides:
            raw = shot.overrides[key]
            if isinstance(raw, list):
                return [str(item) for item in raw]
    return None


def resolve_shot_characters(
    storyboard: Storyboard,
    shot: Shot,
) -> tuple[CharacterDefinition, ...]:
    """Resolve the characters referenced by a shot in deterministic storyboard order.

    If ``shot.overrides`` defines ``character_ids`` or ``characters`` as a list, those
    IDs are resolved directly (an empty list means explicitly zero characters).
    Otherwise, characters are matched by whole-word/phrase occurrence of their
    ``character_id`` or ``name`` in the shot's visual description, image prompt, or
    narrative purpose.
    """
    if not storyboard.characters:
        return ()

    by_id = {char.character_id: char for char in storyboard.characters}
    explicit_ids = _extract_explicit_character_ids(shot)
    if explicit_ids is not None:
        resolved: list[CharacterDefinition] = []
        seen: set[str] = set()
        for cid in explicit_ids:
            if cid not in by_id:
                raise ValueError(
                    f"Shot '{shot.shot_id}' references unknown character_id '{cid}'"
                )
            if cid not in seen:
                resolved.append(by_id[cid])
                seen.add(cid)
        return tuple(resolved)

    search_text = "\n".join(
        part
        for part in (
            shot.visual_description,
            shot.image_prompt,
            shot.narrative_purpose,
        )
        if part
    )
    matched: list[CharacterDefinition] = []
    for char in storyboard.characters:
        tokens = [t.strip() for t in (char.name, char.character_id) if t and t.strip()]
        if any(
            re.search(rf"(?<!\w){re.escape(token)}(?!\w)", search_text, flags=re.IGNORECASE)
            for token in tokens
        ):
            matched.append(char)
    return tuple(matched)
