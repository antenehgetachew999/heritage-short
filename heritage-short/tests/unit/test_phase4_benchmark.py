from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from heritage_short.adapters.mock.image_generator import MockImageGenerator
from heritage_short.adapters.mock.music_generator import MockMusicGenerator
from heritage_short.adapters.mock.video_generator import MockVideoGenerator
from heritage_short.application.run_benchmark import RunBenchmarkUseCase
from heritage_short.benchmark.anonymizer import verify_blind_anonymization
from heritage_short.benchmark.models import BenchmarkCaseSpec, BenchmarkScenarioSpec
from heritage_short.domain.models import Storyboard
from heritage_short.interfaces.cli.app import app
from heritage_short.ports.image_generator import (
    ImageGenerationRequest,
    ImageGenerationResult,
    ImageGeneratorPort,
)


def _load_storyboard() -> Storyboard:
    data = json.loads(Path("tests/fixtures/storyboard_valid.json").read_text(encoding="utf-8"))
    data["music"]["target_duration_sec"] = 2.0
    data["shots"][0]["intended_duration_sec"] = 1.5
    return Storyboard.model_validate(data)


def test_benchmark_comparison_anonymization_cache_and_failure_handling(tmp_path: Path) -> None:
    sb = _load_storyboard()

    class _FrontierStubImageGen(ImageGeneratorPort):
        def generate_image(self, request: ImageGenerationRequest) -> ImageGenerationResult:
            request.output_path.parent.mkdir(parents=True, exist_ok=True)
            request.output_path.write_bytes(b"\x89PNG\r\n\x1a\nfrontier-stub")
            return ImageGenerationResult(
                shot_id=request.shot_id,
                image_path=request.output_path,
                width=request.width,
                height=request.height,
                seed=request.seed,
                provider="frontier_demo",
                model="frontier-v2",
                revision="rev-2",
                device="remote-api",
                latency_ms=12,
                cost_basis="estimated-0.01-usd",
            )

        def release(self) -> None:
            return None

    class _FailingStubImageGen(ImageGeneratorPort):
        def generate_image(self, request: ImageGenerationRequest) -> ImageGenerationResult:
            del request
            raise RuntimeError("simulated provider outage")

        def release(self) -> None:
            return None

    runner = RunBenchmarkUseCase(
        runtime_dir=tmp_path / "rt",
        image_generators={
            "open_mock": MockImageGenerator(),
            "frontier_stub": _FrontierStubImageGen(),
            "failing_stub": _FailingStubImageGen(),
        },
        video_generators={"mock_kb": MockVideoGenerator()},
        music_generators={"mock_synth": MockMusicGenerator()},
    )
    scenarios = [
        BenchmarkScenarioSpec(
            scenario_id="kf_compare",
            title="Keyframe comparison",
            stage="generate_keyframe",
            shot_id="shot_001",
            cases=(
                BenchmarkCaseSpec(
                    case_id="case_open",
                    stage="generate_keyframe",
                    label="Open baseline",
                    provider_key="open_mock",
                    shot_id="shot_001",
                ),
                BenchmarkCaseSpec(
                    case_id="case_frontier",
                    stage="generate_keyframe",
                    label="Frontier stub",
                    provider_key="frontier_stub",
                    shot_id="shot_001",
                ),
                BenchmarkCaseSpec(
                    case_id="case_fail",
                    stage="generate_keyframe",
                    label="Failing stub",
                    provider_key="failing_stub",
                    shot_id="shot_001",
                ),
            ),
            comparability_notes=("Mock vs stub comparability test.",),
        )
    ]

    first = runner.run(sb, scenarios=scenarios, seed=42)
    assert first.total_cases == 3
    assert first.succeeded_count == 2
    assert first.failed_count == 1
    assert first.cache_hits == 0

    metrics = json.loads(first.metrics_path.read_text(encoding="utf-8"))
    assert metrics["records"][0]["measured_latency"] is True
    assert metrics["records"][0]["cache_status"] == "miss"
    assert metrics["records"][2]["status"] == "failed"
    assert "simulated provider outage" in metrics["records"][2]["error"]

    # Blind review pack has zero provider/model leaks
    pack_text = first.review_pack_path.read_text(encoding="utf-8")
    assert "frontier_demo" not in pack_text
    assert "frontier-v2" not in pack_text
    assert "mock-image-v1" not in pack_text

    # Anonymization verifier catches leaks
    leaked = tmp_path / "leaked.json"
    leaked.write_text('{"model": "frontier-v2"}', encoding="utf-8")
    with pytest.raises(ValueError, match="leaked"):
        verify_blind_anonymization(leaked, ["frontier-v2"])

    # Second run hits cache for succeeded cases
    second = runner.run(sb, scenarios=scenarios, seed=42)
    assert second.cache_hits == 2
    metrics2 = json.loads(second.metrics_path.read_text(encoding="utf-8"))
    hit_recs = [r for r in metrics2["records"] if r["cache_status"] == "hit"]
    assert len(hit_recs) == 2
    assert all(r["measured_latency"] is False and r["latency_ms"] == 0 for r in hit_recs)

    # Human-only review gate requires >= 5 reviewers
    for idx in range(1, 5):
        runner.record_review(
            first.benchmark_id,
            reviewer_id=f"rev_{idx}",
            scenario_id="kf_compare",
            preferred_option="option_A",
            comment=f"Reviewer {idx} prefers A",
        )
    _j4, _m4, payload4 = runner.build_report(first.benchmark_id, min_reviewers=5)
    assert payload4["reviewer_summary"]["meets_reviewer_gate"] is False
    assert payload4["operational_metrics"]["failure_rate"] == round(1 / 3, 4)

    runner.record_review(
        first.benchmark_id,
        reviewer_id="rev_5",
        scenario_id="kf_compare",
        preferred_option="tie",
        comment="Both look comparable",
    )
    j5, m5, payload5 = runner.build_report(first.benchmark_id, min_reviewers=5)
    assert payload5["reviewer_summary"]["meets_reviewer_gate"] is True
    assert payload5["reviewer_summary"]["unique_reviewer_count"] == 5
    assert j5.exists() and m5.exists()
    assert "Operational Metrics (Reported Separately)" in m5.read_text(encoding="utf-8")


def test_benchmark_cli_run_review_and_report(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HERITAGE_SHORT_RUNTIME_DIR", str(tmp_path / "rt"))
    monkeypatch.setenv("HERITAGE_SHORT_RUNS_JSONL", str(tmp_path / "runs.jsonl"))
    monkeypatch.setenv("HERITAGE_SHORT_IMAGE_WIDTH", "128")
    monkeypatch.setenv("HERITAGE_SHORT_IMAGE_HEIGHT", "128")

    sb = _load_storyboard()
    sb_path = tmp_path / "sb.json"
    sb_path.write_text(json.dumps(sb.model_dump(mode="json")), encoding="utf-8")

    cli = CliRunner()
    res_run = cli.invoke(
        app,
        [
            "benchmark-run",
            str(sb_path),
            "--stage",
            "generate_keyframe",
            "--stage",
            "generate_music_candidates",
            "--shot",
            "shot_001",
            "--seed",
            "7",
        ],
    )
    assert res_run.exit_code == 0, res_run.output
    run_json = json.loads(res_run.stdout)
    bench_id = run_json["benchmark_id"]
    assert run_json["total_cases"] == 4
    assert run_json["succeeded_count"] == 4

    # Invalid option rejected
    bad_rev = cli.invoke(
        app,
        [
            "benchmark-review",
            bench_id,
            "--reviewer",
            "r1",
            "--scenario",
            "keyframe_shot_001",
            "--prefer",
            "option_Z",
            "--comment",
            "invalid",
        ],
    )
    assert bad_rev.exit_code == 1

    for idx in range(1, 6):
        ok_rev = cli.invoke(
            app,
            [
                "benchmark-review",
                bench_id,
                "--reviewer",
                f"reviewer_{idx}",
                "--scenario",
                "keyframe_shot_001",
                "--prefer",
                "option_A",
                "--comment",
                "Clean framing",
            ],
        )
        assert ok_rev.exit_code == 0, ok_rev.output

    res_rep = cli.invoke(app, ["benchmark-report", bench_id])
    assert res_rep.exit_code == 0, res_rep.output
    rep_json = json.loads(res_rep.stdout)
    assert rep_json["reviewer_summary"]["meets_reviewer_gate"] is True
    assert Path(rep_json["report_md_path"]).exists()
