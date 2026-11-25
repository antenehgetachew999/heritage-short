from __future__ import annotations

import json
import wave
from pathlib import Path

import pytest
from typer.testing import CliRunner

from heritage_short.adapters.ffmpeg.basic_assembler import BasicFfmpegRadioCutAssembler
from heritage_short.adapters.filesystem.artifact_repository import ArtifactRepository
from heritage_short.adapters.filesystem.music_selection_store import FilesystemMusicSelectionStore
from heritage_short.adapters.filesystem.run_repository import RunRepository
from heritage_short.adapters.filesystem.workflow_state_store import FilesystemWorkflowStateStore
from heritage_short.adapters.mock.music_generator import MockMusicGenerator, _write_instrumental_wav
from heritage_short.adapters.mock.speech_generator import MockSpeechGenerator
from heritage_short.adapters.subtitles.srt_writer import SrtSubtitleWriter
from heritage_short.application.generate_music import (
    GenerateMusicUseCase,
    MusicGenerationDefaults,
    validate_audio_file,
)
from heritage_short.application.ports.workflow_engine import TransientTaskError
from heritage_short.application.run_film import RunFilmUseCase
from heritage_short.domain.models import Storyboard
from heritage_short.interfaces.cli.app import app
from heritage_short.ports.music_generator import (
    MusicCandidateResult,
    MusicGenerationRequest,
    MusicGenerationResult,
    MusicGeneratorPort,
)
from heritage_short.ports.radio_cut_assembler import RadioCutAssembleRequest
from heritage_short.workflow.dag_builder import WorkflowDagBuilder
from heritage_short.workflow.executor import WorkflowExecutor
from heritage_short.workflow.retry import RetryPolicy


def _load_storyboard() -> Storyboard:
    data = json.loads(Path("tests/fixtures/storyboard_valid.json").read_text(encoding="utf-8"))
    return Storyboard.model_validate(data)


def test_mock_music_generator_creates_distinct_valid_wav_candidates(tmp_path: Path) -> None:
    gen = MockMusicGenerator()
    req = MusicGenerationRequest(
        project_id="proj_01",
        mode="instrumental",
        mood="reflective",
        style="acoustic",
        target_duration_sec=2.0,
        output_dir=tmp_path / "cands",
        instruments=("piano",),
        tempo_bpm=80,
        key="C",
        candidate_count=3,
        seed=42,
    )
    res = gen.generate_candidates(req)
    assert len(res.candidates) == 3
    ids = [c.candidate_id for c in res.candidates]
    paths = [c.audio_path for c in res.candidates]
    assert ids == ["cand_01", "cand_02", "cand_03"]
    assert len(set(paths)) == 3
    for cand in res.candidates:
        ok, dur, sr, ch, err = validate_audio_file(cand.audio_path)
        assert ok is True, err
        assert abs(dur - 2.0) < 0.05
        assert sr == 22050
        assert ch == 1
        assert "mock_synthetic_audio_not_ai_music" in cand.limitations

    # Reject invalid wav
    bad = tmp_path / "bad.wav"
    bad.write_bytes(b"not-a-wav")
    ok_bad, *_ = validate_audio_file(bad)
    assert ok_bad is False


def test_music_partial_candidate_failure_preserves_valid_candidates_and_rejects_bad_selection(
    tmp_path: Path,
) -> None:
    sb = _load_storyboard()

    class _PartialFailMusicGen(MusicGeneratorPort):
        def generate_candidates(self, request: MusicGenerationRequest) -> MusicGenerationResult:
            good_path = request.output_dir / "cand_01.wav"
            _write_instrumental_wav(
                good_path,
                duration_sec=1.5,
                base_freq_hz=220.0,
                tempo_bpm=80,
            )
            bad_path = request.output_dir / "cand_02.wav"
            bad_path.parent.mkdir(parents=True, exist_ok=True)
            bad_path.write_bytes(b"corrupt")
            return MusicGenerationResult(
                candidates=(
                    MusicCandidateResult(
                        candidate_id="cand_01",
                        audio_path=good_path,
                        audio_format="wav",
                        duration_sec=1.5,
                        sample_rate=22050,
                        channels=1,
                        seed=42,
                        provider="mock",
                        model="mock-v1",
                        revision="offline",
                        status="succeeded",
                    ),
                    MusicCandidateResult(
                        candidate_id="cand_02",
                        audio_path=bad_path,
                        audio_format="wav",
                        duration_sec=1.5,
                        sample_rate=22050,
                        channels=1,
                        seed=43,
                        provider="mock",
                        model="mock-v1",
                        revision="offline",
                        status="succeeded",
                    ),
                ),
                provider="mock",
                model="mock-v1",
                revision="offline",
            )

        def release(self) -> None:
            return None

    store = FilesystemMusicSelectionStore(runtime_dir=tmp_path / "rt")
    dag_builder = WorkflowDagBuilder(
        cache_root=tmp_path / "cache" / "tasks",
        asset_root=tmp_path,
        music_selection_lookup=store.get_selected_candidate_id,
    )
    executor = WorkflowExecutor(
        dag_builder=dag_builder,
        artifacts_root=tmp_path / "cache" / "artifacts",
    )
    uc = GenerateMusicUseCase(
        workflow_engine=executor,
        music_generator=_PartialFailMusicGen(),
        selection_store=store,
    )
    out = uc.run(sb)
    assert out.status == "succeeded"
    assert out.selected_candidate_id == "cand_01"
    assert out.selection_mode == "deterministic_default_first_valid"
    by_id = {c.candidate_id: c for c in out.candidates}
    assert by_id["cand_01"].is_usable is True
    assert by_id["cand_02"].is_usable is False

    # Reject nonexistent or unusable candidate selection
    with pytest.raises(ValueError, match="not found"):
        uc.select_candidate(sb, "cand_99")
    with pytest.raises(ValueError, match="not usable"):
        uc.select_candidate(sb, "cand_02")


def test_music_workflow_caching_invalidation_retry_resume_and_cli_selection(
    tmp_path: Path,
) -> None:
    sb = _load_storyboard()
    payload = sb.model_dump(mode="json")
    payload["music"]["target_duration_sec"] = 2.0
    sb = Storyboard.model_validate(payload)
    sb_path = tmp_path / "sb.json"
    sb_path.write_text(json.dumps(sb.model_dump(mode="json")), encoding="utf-8")

    env = {
        "HERITAGE_SHORT_RUNTIME_DIR": str(tmp_path / "pipeline-data"),
        "HERITAGE_SHORT_RUNS_JSONL": str(tmp_path / "runs.jsonl"),
        "HERITAGE_SHORT_SCHEMA_PATH": str(Path("schema/storyboard.schema.json").resolve()),
    }
    runner = CliRunner()

    # 1. Generate music candidates + deterministic default selection
    res_gen = runner.invoke(app, ["generate-music", str(sb_path)], env=env)
    assert res_gen.exit_code == 0, res_gen.stderr
    gen_data = json.loads(res_gen.stdout)
    assert gen_data["status"] == "succeeded"
    assert gen_data["selected_candidate_id"] == "cand_01"
    assert len(gen_data["candidates"]) == 3

    # 2. List candidates
    res_list = runner.invoke(app, ["list-music", str(sb_path)], env=env)
    assert res_list.exit_code == 0, res_list.stderr
    list_data = json.loads(res_list.stdout)
    assert len(list_data["candidates"]) == 3

    # 3. Select cand_02 via CLI -> updates selection without regenerating candidates
    res_sel = runner.invoke(
        app,
        ["select-music", str(sb_path), "cand_02", "--reason", "warmer chord"],
        env=env,
    )
    assert res_sel.exit_code == 0, res_sel.stderr
    sel_data = json.loads(res_sel.stdout)
    assert sel_data["candidate_id"] == "cand_02"

    # 4. Dry-run plan shows generate_music_candidates is HIT, select_music_candidate & assemble MISS
    res_plan = runner.invoke(app, ["plan", str(sb_path)], env=env)
    assert res_plan.exit_code == 0, res_plan.stderr
    plan_data = json.loads(res_plan.stdout)
    decisions = {d["task_id"]: d for d in plan_data["task_cache_decisions"]}
    assert decisions["global.generate_music_candidates"]["cache_status"] == "hit"
    assert decisions["global.select_music_candidate"]["cache_status"] == "miss"
    assert decisions["global.assemble_final"]["cache_status"] == "miss"

    # 5. Re-running generate-music reuses generate_music_candidates cache and selects cand_02
    res_gen2 = runner.invoke(app, ["generate-music", str(sb_path)], env=env)
    assert res_gen2.exit_code == 0, res_gen2.stderr
    gen2_data = json.loads(res_gen2.stdout)
    assert gen2_data["selected_candidate_id"] == "cand_02"
    assert gen2_data["cached_count"] >= 2

    # 6. Unrelated shot visual edit does NOT invalidate generate_music_candidates
    sb_shot_edit = sb.model_copy(deep=True)
    sb_shot_edit.shots[0].visual_description = "changed visual description only"
    sb_shot_path = tmp_path / "sb_shot_edit.json"
    sb_shot_path.write_text(json.dumps(sb_shot_edit.model_dump(mode="json")), encoding="utf-8")
    res_plan_shot = runner.invoke(app, ["plan", str(sb_shot_path)], env=env)
    assert res_plan_shot.exit_code == 0
    decisions_shot = {
        d["task_id"]: d for d in json.loads(res_plan_shot.stdout)["task_cache_decisions"]
    }
    assert decisions_shot["global.generate_music_candidates"]["cache_status"] == "hit"

    # 7. Retry & resume on transient music generator failure
    class _FlakyMusicGen(MusicGeneratorPort):
        def __init__(self) -> None:
            self.calls = 0
            self.inner = MockMusicGenerator()
            self.fail = True

        def generate_candidates(self, request: MusicGenerationRequest) -> MusicGenerationResult:
            self.calls += 1
            if self.fail:
                raise TransientTaskError("transient music error", retry_after_sec=0.0)
            return self.inner.generate_candidates(request)

        def release(self) -> None:
            return None

    store2 = FilesystemMusicSelectionStore(runtime_dir=tmp_path / "rt2")
    dag2 = WorkflowDagBuilder(
        cache_root=tmp_path / "cache2" / "tasks",
        asset_root=tmp_path,
        music_selection_lookup=store2.get_selected_candidate_id,
    )
    exec2 = WorkflowExecutor(
        dag_builder=dag2,
        artifacts_root=tmp_path / "cache2" / "artifacts",
        retry_policy=RetryPolicy(max_attempts=2, base_delay_sec=0.0, max_delay_sec=0.0),
        state_store=FilesystemWorkflowStateStore(
            runtime_dir=tmp_path / "rt2",
            artifacts_root=tmp_path / "cache2" / "artifacts",
        ),
        sleep_fn=lambda _s: None,
    )
    flaky = _FlakyMusicGen()
    uc2 = GenerateMusicUseCase(
        workflow_engine=exec2,
        music_generator=flaky,
        selection_store=store2,
        defaults=MusicGenerationDefaults(candidate_count=2),
    )
    failed_res = uc2.run(sb)
    assert failed_res.status == "failed"
    assert flaky.calls == 2

    flaky.fail = False
    resumed_res = uc2.run(sb, resume_run_id=failed_res.run_id)
    assert resumed_res.status == "succeeded"
    assert resumed_res.resumed is True
    assert resumed_res.selected_candidate_id == "cand_01"


def test_assembly_integrates_selected_music_with_volume_fades_and_manifest(
    tmp_path: Path,
) -> None:
    sb = _load_storyboard()
    payload = sb.model_dump(mode="json")
    for s in payload["shots"]:
        s["intended_duration_sec"] = 1.5
    payload["music"]["target_duration_sec"] = 1.0  # shorter than 3.0s film -> tests loop/trim
    sb = Storyboard.model_validate(payload)
    sb_path = tmp_path / "sb.json"
    sb_path.write_text(json.dumps(sb.model_dump(mode="json")), encoding="utf-8")

    rt = tmp_path / "rt"
    store = FilesystemMusicSelectionStore(runtime_dir=rt)
    dag = WorkflowDagBuilder(
        cache_root=rt / "cache" / "tasks",
        asset_root=tmp_path,
        music_selection_lookup=store.get_selected_candidate_id,
    )
    executor = WorkflowExecutor(dag_builder=dag, artifacts_root=rt / "cache" / "artifacts")
    music_uc = GenerateMusicUseCase(
        workflow_engine=executor,
        music_generator=MockMusicGenerator(),
        selection_store=store,
        defaults=MusicGenerationDefaults(
            candidate_count=2,
            volume=0.20,
            fade_in_sec=0.25,
            fade_out_sec=0.25,
        ),
    )

    run_repo = RunRepository(runtime_dir=rt)
    artifact_repo = ArtifactRepository(runtime_dir=rt)
    film_runner = RunFilmUseCase(
        run_repository=run_repo,
        artifact_repository=artifact_repo,
        speech_generator=MockSpeechGenerator(),
        subtitle_writer=SrtSubtitleWriter(),
        assembler=BasicFfmpegRadioCutAssembler(),
        music_generator=music_uc,
    )
    out = film_runner.run(sb, sb_path, use_generated_music=True)
    assert out.output_video_path.exists()
    assert abs(out.measured_duration_sec - 3.0) < 0.3

    artifacts_raw = json.loads(out.artifacts_manifest_path.read_text(encoding="utf-8"))
    kinds = {a["kind"]: a for a in artifacts_raw}
    assert "selected_music" in kinds
    assert kinds["selected_music"]["metadata"]["candidate_id"] == "cand_01"
    with wave.open(kinds["selected_music"]["path"], "rb") as wf:
        assert wf.getnframes() > 0

    # Invalid explicit music track raises RuntimeError rather than silently substituting
    nar_wav = tmp_path / "nar.wav"
    _write_instrumental_wav(nar_wav, duration_sec=0.5, base_freq_hz=200.0, tempo_bpm=80)
    assembler = BasicFfmpegRadioCutAssembler()
    with pytest.raises(RuntimeError, match="missing or empty"):
        assembler.assemble(
            RadioCutAssembleRequest(
                run_id="bad_music",
                total_duration_sec=1.5,
                narration_segments=[nar_wav],
                subtitles_path=out.subtitles_path,
                output_dir=tmp_path / "bad_out",
                visuals_dir=tmp_path / "bad_vis",
                music_dir=tmp_path / "bad_mus",
                music_track_path=tmp_path / "nonexistent_music.wav",
            )
        )



def _wav_rms_slice(path: Path, start_sec: float, end_sec: float) -> tuple[float, int]:
    import math
    import struct

    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)
    samples = struct.unpack(f"<{len(raw) // 2}h", raw)
    s0 = max(0, int(start_sec * sr) * ch)
    s1 = min(len(samples), int(end_sec * sr) * ch)
    chunk = samples[s0:s1]
    if not chunk:
        return 0.0, 0
    rms = math.sqrt(sum(x * x for x in chunk) / len(chunk))
    peak = max(abs(x) for x in chunk)
    return rms, peak


def test_audit_stale_selection_protection_and_non_overwrite(tmp_path: Path) -> None:
    sb = _load_storyboard()
    payload = sb.model_dump(mode="json")
    payload["music"]["target_duration_sec"] = 1.5
    sb1 = Storyboard.model_validate(payload)

    rt = tmp_path / "rt"
    store = FilesystemMusicSelectionStore(runtime_dir=rt)
    dag = WorkflowDagBuilder(
        cache_root=rt / "cache" / "tasks",
        asset_root=tmp_path,
        music_selection_lookup=store.get_selected_candidate_id,
    )
    executor = WorkflowExecutor(dag_builder=dag, artifacts_root=rt / "cache" / "artifacts")
    uc = GenerateMusicUseCase(
        workflow_engine=executor,
        music_generator=MockMusicGenerator(),
        selection_store=store,
        defaults=MusicGenerationDefaults(candidate_count=2),
    )

    out1 = uc.run(sb1)
    assert out1.status == "succeeded"
    fp1_cand1_path = Path(out1.candidates[0].audio_path)
    fp1_bytes = fp1_cand1_path.read_bytes()

    # Explicit selection bound to fp1
    uc.select_candidate(sb1, "cand_02", reason="chosen for fp1")

    # Force-regenerate with unchanged inputs preserves explicit cand_02 selection
    out_forced = uc.run(sb1, force=True)
    assert out_forced.status == "succeeded"
    assert out_forced.selected_candidate_id == "cand_02"

    # Change music mood -> new fingerprint fp2, fp1 artifact untouched, old selection rejected!
    payload2 = sb1.model_dump(mode="json")
    payload2["music"]["mood"] = "joyful"
    sb2 = Storyboard.model_validate(payload2)
    out2 = uc.run(sb2)
    assert out2.status == "failed"
    assert fp1_cand1_path.read_bytes() == fp1_bytes
    assert Path(out2.candidates[0].audio_path).parent != fp1_cand1_path.parent

    # Re-selecting from new candidates succeeds
    uc.select_candidate(sb2, "cand_02", reason="confirmed for fp2")
    out2_ok = uc.run(sb2)
    assert out2_ok.status == "succeeded"
    assert out2_ok.selected_candidate_id == "cand_02"


def test_audit_ffmpeg_fades_volume_no_clipping_and_selection_switch(tmp_path: Path) -> None:
    sb = _load_storyboard()
    payload = sb.model_dump(mode="json")
    for s in payload["shots"]:
        s["intended_duration_sec"] = 1.5
    payload["music"]["target_duration_sec"] = 1.0  # shorter than 3.0s -> tests looping/trim
    sb = Storyboard.model_validate(payload)
    sb_path = tmp_path / "sb.json"
    sb_path.write_text(json.dumps(sb.model_dump(mode="json")), encoding="utf-8")

    rt = tmp_path / "rt"
    store = FilesystemMusicSelectionStore(runtime_dir=rt)
    dag = WorkflowDagBuilder(
        cache_root=rt / "cache" / "tasks",
        asset_root=tmp_path,
        music_selection_lookup=store.get_selected_candidate_id,
    )
    executor = WorkflowExecutor(dag_builder=dag, artifacts_root=rt / "cache" / "artifacts")
    music_uc = GenerateMusicUseCase(
        workflow_engine=executor,
        music_generator=MockMusicGenerator(),
        selection_store=store,
        defaults=MusicGenerationDefaults(
            candidate_count=2,
            volume=0.40,
            fade_in_sec=0.4,
            fade_out_sec=0.4,
        ),
    )

    run_repo = RunRepository(runtime_dir=rt)
    artifact_repo = ArtifactRepository(runtime_dir=rt)
    film_runner = RunFilmUseCase(
        run_repository=run_repo,
        artifact_repository=artifact_repo,
        speech_generator=MockSpeechGenerator(),
        subtitle_writer=SrtSubtitleWriter(),
        assembler=BasicFfmpegRadioCutAssembler(),
        music_generator=music_uc,
    )

    # Run A: default cand_01
    out_a = film_runner.run(sb, sb_path, use_generated_music=True)
    artifacts_a = {
        a["kind"]: a for a in json.loads(out_a.artifacts_manifest_path.read_text(encoding="utf-8"))
    }
    assert artifacts_a["selected_music"]["metadata"]["candidate_id"] == "cand_01"
    music_wav_a = Path(artifacts_a["selected_music"]["path"])
    ok, dur, _sr, _ch, err = validate_audio_file(music_wav_a)
    assert ok is True, err
    assert abs(dur - 3.0) < 0.05

    # Verify fade-in, middle, fade-out RMS & no clipping in mix
    rms_start, _ = _wav_rms_slice(music_wav_a, 0.0, 0.15)
    rms_mid, _ = _wav_rms_slice(music_wav_a, 1.0, 2.0)
    rms_end, _ = _wav_rms_slice(music_wav_a, 2.85, 3.0)
    assert rms_start < rms_mid
    assert rms_end < rms_mid

    mix_wav_a = out_a.output_video_path.parent / "narration_music_mix.wav"
    _, mix_peak = _wav_rms_slice(mix_wav_a, 0.0, 3.0)
    assert 0 < mix_peak <= 32767

    # Switch to cand_02 without regenerating candidates -> assembly uses cand_02 audio!
    music_uc.select_candidate(sb, "cand_02", reason="switch to B")
    out_b = film_runner.run(sb, sb_path, use_generated_music=True)
    artifacts_b = {
        a["kind"]: a for a in json.loads(out_b.artifacts_manifest_path.read_text(encoding="utf-8"))
    }
    assert artifacts_b["selected_music"]["metadata"]["candidate_id"] == "cand_02"
    music_wav_b = Path(artifacts_b["selected_music"]["path"])
    assert music_wav_b.read_bytes() != music_wav_a.read_bytes()
