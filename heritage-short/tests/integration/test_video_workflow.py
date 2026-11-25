from __future__ import annotations

import json
import subprocess
from functools import lru_cache
from pathlib import Path

from heritage_short.adapters.ffmpeg.video_validation import discover_ffmpeg
from heritage_short.adapters.filesystem.workflow_state_store import FilesystemWorkflowStateStore
from heritage_short.adapters.mock.image_generator import MockImageGenerator
from heritage_short.adapters.mock.speech_generator import MockSpeechGenerator
from heritage_short.adapters.subtitles.srt_writer import SrtSubtitleWriter
from heritage_short.application.generate_keyframes import (
    GenerateVideosUseCase,
    ImageGenerationDefaults,
)
from heritage_short.application.ports.repositories import (
    ArtifactRepositoryPort,
    RunRepositoryPort,
    RunWorkspacePaths,
)
from heritage_short.application.ports.workflow_engine import TransientTaskError
from heritage_short.application.run_film import RunFilmUseCase
from heritage_short.domain.models import ArtifactMetadata, RunManifest, Storyboard
from heritage_short.ports.radio_cut_assembler import (
    RadioCutAssembleRequest,
    RadioCutAssembleResult,
    RadioCutAssemblerPort,
)
from heritage_short.ports.video_generator import (
    VideoGenerationRequest,
    VideoGenerationResult,
    VideoGeneratorPort,
)
from heritage_short.workflow.dag_builder import WorkflowDagBuilder
from heritage_short.workflow.executor import WorkflowExecutor
from heritage_short.workflow.retry import RetryPolicy


@lru_cache(maxsize=1)
def _sample_valid_mp4_bytes() -> bytes:
    import tempfile

    ffmpeg_bin = discover_ffmpeg()
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "sample.mp4"
        proc = subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=64x64:d=0.2",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-r",
                "10",
                str(out),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, proc.stderr
        return out.read_bytes()


def _load_storyboard() -> Storyboard:
    data = json.loads(Path("tests/fixtures/storyboard_valid.json").read_text(encoding="utf-8"))
    return Storyboard.model_validate(data)


class _RecordingVideoGenerator(VideoGeneratorPort):
    def __init__(self, *, fail_shot1_attempts: int = 0, fail_always: bool = False) -> None:
        self.requests: list[VideoGenerationRequest] = []
        self.fail_shot1_attempts = fail_shot1_attempts
        self.fail_always = fail_always
        self.released = False
        self._attempts: dict[str, int] = {}

    def generate_video(self, request: VideoGenerationRequest) -> VideoGenerationResult:
        self.requests.append(request)
        count = self._attempts.get(request.shot_id, 0) + 1
        self._attempts[request.shot_id] = count
        if self.fail_always or (
            request.shot_id == "shot_001" and count <= self.fail_shot1_attempts
        ):
            raise TransientTaskError("temporary video failure", retry_after_sec=0.0)
        request.output_path.parent.mkdir(parents=True, exist_ok=True)
        request.output_path.write_bytes(_sample_valid_mp4_bytes())
        return VideoGenerationResult(
            shot_id=request.shot_id,
            video_path=request.output_path,
            width=request.width,
            height=request.height,
            seed=request.seed,
            provider="mock",
            model="ffmpeg-ken-burns-v1",
            revision="offline",
            device="cpu",
            latency_ms=1,
            parameters={"motion_prompt": request.motion_prompt},
            limitations=("ken_burns_deterministic_animation_not_ai_video",),
            fps=request.fps,
            duration_sec=request.duration_sec,
        )

    def release(self) -> None:
        self.released = True


def test_video_workflow_plan_execution_cache_force_selective_and_assembly_invalidation(
    tmp_path: Path,
) -> None:
    sb = _load_storyboard()
    dag_builder = WorkflowDagBuilder(cache_root=tmp_path / "cache" / "tasks", asset_root=tmp_path)
    plan = dag_builder.build_plan(sb)
    by_id = {task.task_id: task for task in plan.tasks}

    assert "shot.shot_001.generate_motion_video" in by_id
    assert by_id["shot.shot_001.generate_motion_video"].dependencies == (
        "shot.shot_001.generate_keyframe",
    )
    assert "shot.shot_001.generate_motion_video" in by_id["global.assemble_final"].dependencies

    video_gen = _RecordingVideoGenerator()
    executor = WorkflowExecutor(dag_builder=dag_builder, sleep_fn=lambda _s: None)
    use_case = GenerateVideosUseCase(
        workflow_engine=executor,
        image_generator=MockImageGenerator(),
        video_generator=video_gen,
        defaults=ImageGenerationDefaults(provider="mock"),
        asset_root=tmp_path,
    )

    first = use_case.run(sb)
    assert first.status == "succeeded"
    assert video_gen.released is True
    assert set(first.generated_videos.keys()) == {"shot_001", "shot_002"}
    assert Path(first.generated_videos["shot_001"]).stat().st_size > 0
    req_by_shot = {r.shot_id: r for r in video_gen.requests}
    assert req_by_shot["shot_001"].keyframe_image == Path(first.generated_images["shot_001"])
    assert req_by_shot["shot_001"].motion_prompt == sb.shots[0].motion_prompt

    # Cache hit avoids repeated generation
    video_gen.requests.clear()
    second = use_case.run(sb)
    assert second.status == "succeeded"
    assert video_gen.requests == []
    assert second.cached_count >= 5

    # Selective shot_001 motion_prompt edit regenerates only shot_001 video
    payload = sb.model_dump(mode="json")
    payload["shots"][0]["motion_prompt"] = "slow zoom out"
    sb_edit = Storyboard.model_validate(payload)
    dry = executor.build_dry_run(sb_edit)
    dry_by_id = {d.task_id: d for d in dry.decisions}
    assert dry_by_id["shot.shot_001.generate_motion_video"].cache_status == "miss"
    assert dry_by_id["shot.shot_002.generate_motion_video"].cache_status == "hit"
    assert dry_by_id["global.assemble_final"].cache_status == "miss"

    video_gen.requests.clear()
    third = use_case.run(sb_edit)
    assert third.status == "succeeded"
    assert [r.shot_id for r in video_gen.requests] == ["shot_001"]

    # Force regeneration invokes generator again
    video_gen.requests.clear()
    fourth = use_case.run(sb_edit, target_shots=("shot_002",), force=True)
    assert fourth.status == "succeeded"
    assert [r.shot_id for r in video_gen.requests] == ["shot_002"]


def test_video_workflow_retry_failure_and_resume(tmp_path: Path) -> None:
    sb = _load_storyboard()
    dag_builder = WorkflowDagBuilder(cache_root=tmp_path / "cache" / "tasks", asset_root=tmp_path)
    executor = WorkflowExecutor(
        dag_builder=dag_builder,
        retry_policy=RetryPolicy(max_attempts=2, base_delay_sec=0.0, max_delay_sec=0.0),
        sleep_fn=lambda _s: None,
    )

    # Retry succeeds on attempt 2
    retry_gen = _RecordingVideoGenerator(fail_shot1_attempts=1)
    uc_retry = GenerateVideosUseCase(
        workflow_engine=executor,
        image_generator=MockImageGenerator(),
        video_generator=retry_gen,
        defaults=ImageGenerationDefaults(provider="mock"),
        asset_root=tmp_path,
    )
    res_retry = uc_retry.run(sb)
    assert res_retry.status == "succeeded"

    # Failure after max retries is recorded truthfully, and resume recovers
    fail_gen = _RecordingVideoGenerator(fail_always=True)
    dag_builder2 = WorkflowDagBuilder(cache_root=tmp_path / "cache2" / "tasks", asset_root=tmp_path)
    executor2 = WorkflowExecutor(
        dag_builder=dag_builder2,
        artifacts_root=tmp_path / "cache2" / "artifacts",
        retry_policy=RetryPolicy(max_attempts=2, base_delay_sec=0.0, max_delay_sec=0.0),
        state_store=FilesystemWorkflowStateStore(
            runtime_dir=tmp_path / "rt2",
            artifacts_root=tmp_path / "cache2" / "artifacts",
        ),
        sleep_fn=lambda _s: None,
    )
    uc_fail = GenerateVideosUseCase(
        workflow_engine=executor2,
        image_generator=MockImageGenerator(),
        video_generator=fail_gen,
        defaults=ImageGenerationDefaults(provider="mock"),
        asset_root=tmp_path,
    )
    res_fail = uc_fail.run(sb)
    assert res_fail.status == "failed"
    assert res_fail.failed_count >= 1

    # Resume the failed run after clearing the transient error
    fail_gen.fail_always = False
    fail_gen.requests.clear()
    res_resumed = uc_fail.run(sb, resume_run_id=res_fail.run_id)
    assert res_resumed.resumed is True
    assert res_resumed.run_id == res_fail.run_id
    assert res_resumed.status == "succeeded"
    assert res_resumed.cached_count >= 4
    assert len(fail_gen.requests) == 2


def test_run_film_consumes_mixed_videos_keyframes_and_no_media_fallback(tmp_path: Path) -> None:
    sb = _load_storyboard()
    sb_path = tmp_path / "storyboard.json"
    sb_path.write_text(json.dumps(sb.model_dump(mode="json")), encoding="utf-8")

    # Add shot_003 so we test 1: video, 2: keyframe fallback, 3: no-media fallback
    payload = sb.model_dump(mode="json")
    shot3 = dict(payload["shots"][1])
    shot3["shot_id"] = "shot_003"
    shot3["sequence"] = 3
    payload["shots"].append(shot3)
    sb3 = Storyboard.model_validate(payload)

    vid1 = tmp_path / "shot_001.mp4"
    vid1.write_bytes(b"mp4-1")
    img2 = tmp_path / "shot_002.png"
    img2.write_bytes(b"\x89PNG\r\n\x1a\n")

    class _StubVideoUseCase:
        def run(self, storyboard: Storyboard) -> object:
            del storyboard
            return type(
                "Out",
                (),
                {
                    "status": "failed",
                    "generated_videos": {"shot_001": str(vid1)},
                    "generated_images": {"shot_002": str(img2)},
                },
            )()

    captured_requests: list[RadioCutAssembleRequest] = []

    class _RecordingAssembler(RadioCutAssemblerPort):
        def assemble(self, request: RadioCutAssembleRequest) -> RadioCutAssembleResult:
            captured_requests.append(request)
            out_vid = request.output_dir / "radio_cut.mp4"
            out_vid.parent.mkdir(parents=True, exist_ok=True)
            out_vid.write_bytes(b"final-mp4")
            return RadioCutAssembleResult(
                visual_path=request.visuals_dir / "assembled_visual.mp4",
                music_path=request.music_dir / "placeholder_music.wav",
                narration_mix_path=request.output_dir / "mix.wav",
                output_video_path=out_vid,
                measured_duration_sec=request.total_duration_sec,
            )

    class _StubRunRepo(RunRepositoryPort):
        def assert_storyboard_approved_for_film(self, storyboard_path: Path) -> None:
            del storyboard_path

        def create_run_manifest(self, storyboard_path: Path, schema_version: str) -> RunManifest:
            from datetime import UTC, datetime

            return RunManifest(
                run_id="run_mixed",
                mode="run",
                storyboard_path=storyboard_path,
                storyboard_sha256="abc",
                schema_version=schema_version,
                created_at=datetime.now(UTC),
            )

        def prepare_run_workspace(self, run_id: str) -> RunWorkspacePaths:
            base = tmp_path / "runs" / run_id
            for sub in ("narration", "subtitles", "output", "visuals", "music"):
                (base / sub).mkdir(parents=True, exist_ok=True)
            return RunWorkspacePaths(
                narration_dir=base / "narration",
                subtitles_dir=base / "subtitles",
                output_dir=base / "output",
                visuals_dir=base / "visuals",
                music_dir=base / "music",
            )

        def write_manifest(self, manifest: RunManifest) -> Path:
            p = tmp_path / "runs" / manifest.run_id / "manifest.json"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("{}", encoding="utf-8")
            return p

        def write_run_summary(self, run_id: str, summary: dict[str, object]) -> Path:
            del summary
            p = tmp_path / "runs" / run_id / "summary.json"
            p.write_text("{}", encoding="utf-8")
            return p

    class _StubArtifactRepo(ArtifactRepositoryPort):
        def write_run_artifacts(self, run_id: str, artifacts: list[ArtifactMetadata]) -> Path:
            del artifacts
            p = tmp_path / "runs" / run_id / "artifacts.json"
            p.write_text("{}", encoding="utf-8")
            return p

    runner = RunFilmUseCase(
        run_repository=_StubRunRepo(),
        artifact_repository=_StubArtifactRepo(),
        speech_generator=MockSpeechGenerator(),
        subtitle_writer=SrtSubtitleWriter(),
        assembler=_RecordingAssembler(),
        video_generator=_StubVideoUseCase(),  # type: ignore[arg-type]
    )
    runner.run(sb3, sb_path, use_generated_videos=True)

    assert len(captured_requests) == 1
    assert captured_requests[0].shot_videos == (
        (vid1, None, sb3.shots[0].intended_duration_sec),
        (None, img2, sb3.shots[1].intended_duration_sec),
        (None, None, sb3.shots[2].intended_duration_sec),
    )
