from __future__ import annotations

import json
from pathlib import Path

from heritage_short.domain.models import Storyboard
from heritage_short.workflow.dag_builder import WorkflowDagBuilder


def _load_storyboard(path: str) -> Storyboard:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return Storyboard.model_validate(data)


def test_workflow_dag_builder_builds_deterministic_plan(tmp_path: Path) -> None:
    storyboard = _load_storyboard("tests/fixtures/storyboard_valid.json")
    builder = WorkflowDagBuilder(cache_root=tmp_path / "cache" / "tasks")

    plan_one = builder.build_plan(storyboard)
    plan_two = builder.build_plan(storyboard)

    assert plan_one == plan_two


def test_workflow_dag_builder_separates_visual_and_narration_dependencies(tmp_path: Path) -> None:
    storyboard = _load_storyboard("tests/fixtures/storyboard_valid.json")
    builder = WorkflowDagBuilder(cache_root=tmp_path / "cache" / "tasks")

    plan = builder.build_plan(storyboard)
    tasks = {task.task_id: task for task in plan.tasks}

    ref_task = tasks["global.prepare_reference_sheet"]
    narration_task = tasks["shot.shot_002.generate_narration"]
    keyframe_task = tasks["shot.shot_002.generate_keyframe"]
    video_task = tasks["shot.shot_002.generate_motion_video"]

    assert ref_task.dependencies == ("global.validate_storyboard",)
    assert keyframe_task.dependencies == ("global.prepare_reference_sheet",)
    assert keyframe_task.task_id not in narration_task.dependencies
    assert video_task.dependencies == (keyframe_task.task_id,)


def test_workflow_dag_builder_assembly_depends_on_per_shot_outputs_and_music(
    tmp_path: Path,
) -> None:
    storyboard = _load_storyboard("tests/fixtures/storyboard_valid.json")
    builder = WorkflowDagBuilder(cache_root=tmp_path / "cache" / "tasks")

    plan = builder.build_plan(storyboard)
    tasks = {task.task_id: task for task in plan.tasks}
    assembly = tasks["global.assemble_final"]

    assert "global.select_music_candidate" in assembly.dependencies
    assert "shot.shot_001.generate_motion_video" in assembly.dependencies
    assert "shot.shot_002.generate_motion_video" in assembly.dependencies
    assert "shot.shot_001.build_subtitle_timing" in assembly.dependencies
    assert "shot.shot_002.build_subtitle_timing" in assembly.dependencies
