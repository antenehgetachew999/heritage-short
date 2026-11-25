from __future__ import annotations

import hashlib
import json
import platform
import shutil
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from heritage_short.application.generate_keyframes import ImageGenerationDefaults
from heritage_short.application.generate_music import MusicGenerationDefaults
from heritage_short.benchmark.anonymizer import build_blind_review_pack
from heritage_short.benchmark.models import (
    BenchmarkCaseSpec,
    BenchmarkOperationalRecord,
    BenchmarkScenarioSpec,
    BenchmarkStage,
    HumanReviewEntry,
)
from heritage_short.benchmark.reporter import (
    generate_benchmark_report,
    record_human_review,
)
from heritage_short.domain.models import Shot, Storyboard
from heritage_short.ports.image_generator import ImageGenerationRequest, ImageGeneratorPort
from heritage_short.ports.music_generator import MusicGenerationRequest, MusicGeneratorPort
from heritage_short.ports.video_generator import VideoGenerationRequest, VideoGeneratorPort


@dataclass(frozen=True)
class BenchmarkRunOutput:
    benchmark_id: str
    benchmark_dir: Path
    manifest_path: Path
    metrics_path: Path
    review_pack_path: Path
    blind_key_path: Path
    total_cases: int
    succeeded_count: int
    failed_count: int
    cache_hits: int

    def to_display_dict(self) -> dict[str, Any]:
        return {
            "benchmark_id": self.benchmark_id,
            "benchmark_dir": str(self.benchmark_dir),
            "manifest_path": str(self.manifest_path),
            "metrics_path": str(self.metrics_path),
            "review_pack_path": str(self.review_pack_path),
            "total_cases": self.total_cases,
            "succeeded_count": self.succeeded_count,
            "failed_count": self.failed_count,
            "cache_hits": self.cache_hits,
        }


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp")
    tmp_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    tmp_path.replace(path)


class RunBenchmarkUseCase:
    """Orchestrates provider-neutral Phase 4 benchmarks and human-only blind review packs."""

    def __init__(
        self,
        *,
        runtime_dir: Path,
        image_generators: Mapping[str, ImageGeneratorPort],
        video_generators: Mapping[str, VideoGeneratorPort],
        music_generators: Mapping[str, MusicGeneratorPort],
        image_defaults: ImageGenerationDefaults | None = None,
        music_defaults: MusicGenerationDefaults | None = None,
        ffmpeg_version: str = "unknown",
    ) -> None:
        self.runtime_dir = runtime_dir
        self.image_generators = dict(image_generators)
        self.video_generators = dict(video_generators)
        self.music_generators = dict(music_generators)
        self.image_defaults = image_defaults or ImageGenerationDefaults(provider="mock")
        self.music_defaults = music_defaults or MusicGenerationDefaults()
        self.ffmpeg_version = ffmpeg_version

    def build_default_scenarios(
        self,
        storyboard: Storyboard,
        *,
        stages: Sequence[BenchmarkStage] | None = None,
        shot_id: str | None = None,
        seed: int = 42,
    ) -> list[BenchmarkScenarioSpec]:
        ordered_shots = sorted(storyboard.shots, key=lambda s: s.sequence)
        target_shot = (
            next((s for s in ordered_shots if s.shot_id == shot_id), None)
            if shot_id is not None
            else (ordered_shots[0] if ordered_shots else None)
        )
        if target_shot is None:
            raise ValueError(f"Shot '{shot_id}' not found in storyboard.")

        selected_stages = tuple(stages) if stages else ("generate_keyframe",)
        scenarios: list[BenchmarkScenarioSpec] = []

        for stage in selected_stages:
            if stage == "generate_keyframe":
                keys = list(self.image_generators.keys())
                if len(keys) >= 2:
                    cases = tuple(
                        BenchmarkCaseSpec(
                            case_id=f"kf_{k}",
                            stage="generate_keyframe",
                            label=f"Keyframe ({k})",
                            provider_key=k,
                            shot_id=target_shot.shot_id,
                            seed=seed,
                            draft_mode=storyboard.generation.draft_mode,
                        )
                        for k in keys
                    )
                    notes: tuple[str, ...] = ()
                else:
                    k = keys[0]
                    cases = (
                        BenchmarkCaseSpec(
                            case_id="kf_draft_mode",
                            stage="generate_keyframe",
                            label="Keyframe draft_mode=True",
                            provider_key=k,
                            shot_id=target_shot.shot_id,
                            seed=seed,
                            draft_mode=True,
                            comparability_note="Single provider offline baseline; draft=True.",
                        ),
                        BenchmarkCaseSpec(
                            case_id="kf_standard_mode",
                            stage="generate_keyframe",
                            label="Keyframe draft_mode=False",
                            provider_key=k,
                            shot_id=target_shot.shot_id,
                            seed=seed,
                            draft_mode=False,
                            comparability_note="Single provider offline baseline; draft=False.",
                        ),
                    )
                    notes = (
                        "Only one image provider registered offline; "
                        "comparing draft_mode=True vs draft_mode=False.",
                    )
                scenarios.append(
                    BenchmarkScenarioSpec(
                        scenario_id=f"keyframe_{target_shot.shot_id}",
                        title=f"Keyframe generation for {target_shot.shot_id}",
                        stage="generate_keyframe",
                        shot_id=target_shot.shot_id,
                        cases=cases,
                        comparability_notes=notes,
                    )
                )
            elif stage == "generate_motion_video":
                keys = list(self.video_generators.keys())
                if len(keys) >= 2:
                    cases = tuple(
                        BenchmarkCaseSpec(
                            case_id=f"vid_{k}",
                            stage="generate_motion_video",
                            label=f"Video ({k})",
                            provider_key=k,
                            shot_id=target_shot.shot_id,
                            seed=seed,
                            draft_mode=storyboard.generation.draft_mode,
                        )
                        for k in keys
                    )
                    notes = ()
                else:
                    k = keys[0]
                    cases = (
                        BenchmarkCaseSpec(
                            case_id="vid_seed_a",
                            stage="generate_motion_video",
                            label=f"Video seed {seed}",
                            provider_key=k,
                            shot_id=target_shot.shot_id,
                            seed=seed,
                            draft_mode=True,
                        ),
                        BenchmarkCaseSpec(
                            case_id="vid_seed_b",
                            stage="generate_motion_video",
                            label=f"Video seed {seed + 1}",
                            provider_key=k,
                            shot_id=target_shot.shot_id,
                            seed=seed + 1,
                            draft_mode=True,
                        ),
                    )
                    notes = ("Single video provider registered; comparing seed variants.",)
                scenarios.append(
                    BenchmarkScenarioSpec(
                        scenario_id=f"video_{target_shot.shot_id}",
                        title=f"Motion video generation for {target_shot.shot_id}",
                        stage="generate_motion_video",
                        shot_id=target_shot.shot_id,
                        cases=cases,
                        comparability_notes=notes,
                    )
                )
            elif stage == "generate_music_candidates":
                keys = list(self.music_generators.keys())
                if len(keys) >= 2:
                    cases = tuple(
                        BenchmarkCaseSpec(
                            case_id=f"mus_{k}",
                            stage="generate_music_candidates",
                            label=f"Music ({k})",
                            provider_key=k,
                            shot_id=None,
                            seed=seed,
                            draft_mode=storyboard.generation.draft_mode,
                        )
                        for k in keys
                    )
                    notes = ()
                else:
                    k = keys[0]
                    cases = (
                        BenchmarkCaseSpec(
                            case_id="mus_seed_a",
                            stage="generate_music_candidates",
                            label=f"Music seed {seed}",
                            provider_key=k,
                            shot_id=None,
                            seed=seed,
                        ),
                        BenchmarkCaseSpec(
                            case_id="mus_seed_b",
                            stage="generate_music_candidates",
                            label=f"Music seed {seed + 1}",
                            provider_key=k,
                            shot_id=None,
                            seed=seed + 1,
                        ),
                    )
                    notes = ("Single music provider registered; comparing seed variants.",)
                scenarios.append(
                    BenchmarkScenarioSpec(
                        scenario_id="music_score",
                        title="Instrumental music generation",
                        stage="generate_music_candidates",
                        shot_id=None,
                        cases=cases,
                        comparability_notes=notes,
                    )
                )
        return scenarios

    def run(
        self,
        storyboard: Storyboard,
        *,
        scenarios: Sequence[BenchmarkScenarioSpec] | None = None,
        stages: Sequence[BenchmarkStage] | None = None,
        shot_id: str | None = None,
        seed: int = 42,
        use_cache: bool = True,
    ) -> BenchmarkRunOutput:
        resolved_scenarios = (
            list(scenarios)
            if scenarios is not None
            else self.build_default_scenarios(storyboard, stages=stages, shot_id=shot_id, seed=seed)
        )
        benchmark_id = f"bench_{uuid4().hex[:12]}"
        benchmark_dir = self.runtime_dir / "benchmarks" / benchmark_id
        artifacts_dir = benchmark_dir / "artifacts"
        cache_root = self.runtime_dir / "benchmarks" / "cache"
        artifacts_dir.mkdir(parents=True, exist_ok=True)

        records: list[BenchmarkOperationalRecord] = []
        try:
            for scenario in resolved_scenarios:
                for case in scenario.cases:
                    rec = self._run_case(
                        storyboard=storyboard,
                        scenario=scenario,
                        case=case,
                        benchmark_dir=benchmark_dir,
                        artifacts_dir=artifacts_dir,
                        cache_root=cache_root,
                        use_cache=use_cache,
                    )
                    records.append(rec)
        finally:
            for img_gen in self.image_generators.values():
                img_gen.release()
            for vid_gen in self.video_generators.values():
                vid_gen.release()
            for mus_gen in self.music_generators.values():
                mus_gen.release()

        env_info = {
            "python": platform.python_version(),
            "platform": platform.system(),
            "ffmpeg": self.ffmpeg_version,
        }
        all_notes = [
            note
            for s in resolved_scenarios
            for note in s.comparability_notes
        ]
        metrics_path = benchmark_dir / "operational_metrics.json"
        _atomic_write_json(
            metrics_path,
            {
                "schema_version": "1.0.0",
                "benchmark_id": benchmark_id,
                "project_id": storyboard.project.project_id,
                "created_at": datetime.now(UTC).isoformat(),
                "environment": env_info,
                "comparability_notes": all_notes,
                "records": [r.to_dict() for r in records],
            },
        )

        review_pack_path, blind_key_path = build_blind_review_pack(
            benchmark_dir,
            resolved_scenarios,
            records,
            seed=seed,
        )

        succeeded_count = sum(1 for r in records if r.status == "succeeded")
        failed_count = sum(1 for r in records if r.status == "failed")
        cache_hits = sum(1 for r in records if r.cache_status == "hit")
        manifest_path = benchmark_dir / "benchmark_manifest.json"
        _atomic_write_json(
            manifest_path,
            {
                "schema_version": "1.0.0",
                "benchmark_id": benchmark_id,
                "project_id": storyboard.project.project_id,
                "created_at": datetime.now(UTC).isoformat(),
                "environment": env_info,
                "total_cases": len(records),
                "succeeded_count": succeeded_count,
                "failed_count": failed_count,
                "cache_hits": cache_hits,
                "metrics_filename": metrics_path.name,
                "review_pack_filename": "blind_review/review_pack.json",
                "blind_key_filename": blind_key_path.name,
            },
        )
        return BenchmarkRunOutput(
            benchmark_id=benchmark_id,
            benchmark_dir=benchmark_dir,
            manifest_path=manifest_path,
            metrics_path=metrics_path,
            review_pack_path=review_pack_path,
            blind_key_path=blind_key_path,
            total_cases=len(records),
            succeeded_count=succeeded_count,
            failed_count=failed_count,
            cache_hits=cache_hits,
        )

    def record_review(
        self,
        benchmark_id: str,
        *,
        reviewer_id: str,
        scenario_id: str,
        preferred_option: str,
        comment: str,
    ) -> HumanReviewEntry:
        benchmark_dir = self.runtime_dir / "benchmarks" / benchmark_id
        return record_human_review(
            benchmark_dir,
            reviewer_id=reviewer_id,
            scenario_id=scenario_id,
            preferred_option=preferred_option,
            comment=comment,
        )

    def build_report(
        self,
        benchmark_id: str,
        *,
        min_reviewers: int = 5,
    ) -> tuple[Path, Path, dict[str, Any]]:
        benchmark_dir = self.runtime_dir / "benchmarks" / benchmark_id
        return generate_benchmark_report(benchmark_dir, min_reviewers=min_reviewers)

    def _run_case(
        self,
        *,
        storyboard: Storyboard,
        scenario: BenchmarkScenarioSpec,
        case: BenchmarkCaseSpec,
        benchmark_dir: Path,
        artifacts_dir: Path,
        cache_root: Path,
        use_cache: bool,
    ) -> BenchmarkOperationalRecord:
        shot: Shot | None = None
        if case.shot_id is not None:
            shot = next((s for s in storyboard.shots if s.shot_id == case.shot_id), None)

        cache_input = json.dumps(
            {
                "stage": case.stage,
                "provider_key": case.provider_key,
                "shot_id": case.shot_id,
                "prompt": shot.image_prompt or shot.visual_description if shot else "",
                "motion_prompt": shot.motion_prompt if shot else "",
                "music": storyboard.music.model_dump(mode="json"),
                "seed": case.seed,
                "draft_mode": case.draft_mode,
                "width": self.image_defaults.width,
                "height": self.image_defaults.height,
            },
            sort_keys=True,
        )
        cache_hash = hashlib.sha256(cache_input.encode("utf-8")).hexdigest()[:24]
        case_cache_dir = cache_root / cache_hash
        cached_meta_path = case_cache_dir / "record.json"

        if use_cache and cached_meta_path.exists():
            cached_meta = json.loads(cached_meta_path.read_text(encoding="utf-8"))
            cached_art_name = cached_meta.get("artifact_filename")
            if isinstance(cached_art_name, str):
                cached_art_path = case_cache_dir / Path(cached_art_name).name
                if cached_art_path.exists():
                    dest_rel = (
                        f"artifacts/{scenario.scenario_id}_{case.case_id}"
                        f"{cached_art_path.suffix}"
                    )
                    dest_path = benchmark_dir / dest_rel
                    dest_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(cached_art_path, dest_path)
                    return BenchmarkOperationalRecord(
                        case_id=case.case_id,
                        scenario_id=scenario.scenario_id,
                        stage=case.stage,
                        provider_key=case.provider_key,
                        provider=str(cached_meta["provider"]),
                        model=str(cached_meta["model"]),
                        revision=cached_meta.get("revision"),
                        status="succeeded",
                        cache_status="hit",
                        latency_ms=0,
                        measured_latency=False,
                        cost_basis=str(cached_meta.get("cost_basis", "not-applicable")),
                        estimated_cost_usd=cached_meta.get("estimated_cost_usd"),
                        artifact_filename=dest_rel,
                        artifact_sha256=_sha256_file(dest_path),
                        parameters=dict(cached_meta.get("parameters", {})),
                        comparability_note=case.comparability_note,
                    )

        started = time.monotonic()
        try:
            if case.stage == "generate_keyframe":
                if shot is None:
                    raise ValueError(f"Shot '{case.shot_id}' not found.")
                gen = self.image_generators[case.provider_key]
                out_path = artifacts_dir / f"{scenario.scenario_id}_{case.case_id}.png"
                res = gen.generate_image(
                    ImageGenerationRequest(
                        shot_id=shot.shot_id,
                        prompt=shot.image_prompt or shot.visual_description,
                        output_path=out_path,
                        negative_prompt=shot.negative_prompt,
                        visual_style=storyboard.global_style.visual_style,
                        continuity_notes=storyboard.global_style.continuity_notes,
                        width=self.image_defaults.width,
                        height=self.image_defaults.height,
                        seed=case.seed,
                        num_inference_steps=self.image_defaults.num_inference_steps,
                        guidance_scale=self.image_defaults.guidance_scale,
                        draft_mode=case.draft_mode,
                    )
                )
                latency_ms = max(0, round((time.monotonic() - started) * 1000))
                rec = BenchmarkOperationalRecord(
                    case_id=case.case_id,
                    scenario_id=scenario.scenario_id,
                    stage=case.stage,
                    provider_key=case.provider_key,
                    provider=res.provider,
                    model=res.model or "unknown",
                    revision=res.revision,
                    status="succeeded",
                    cache_status="miss",
                    latency_ms=latency_ms,
                    measured_latency=True,
                    cost_basis=res.cost_basis,
                    estimated_cost_usd=None,
                    artifact_filename=f"artifacts/{out_path.name}",
                    artifact_sha256=_sha256_file(res.image_path),
                    parameters=res.parameters,
                    comparability_note=case.comparability_note,
                )
            elif case.stage == "generate_motion_video":
                if shot is None:
                    raise ValueError(f"Shot '{case.shot_id}' not found.")
                kf_path = artifacts_dir / f"{scenario.scenario_id}_{case.case_id}_kf.png"
                img_gen = next(iter(self.image_generators.values()))
                img_gen.generate_image(
                    ImageGenerationRequest(
                        shot_id=shot.shot_id,
                        prompt=shot.image_prompt or shot.visual_description,
                        output_path=kf_path,
                        width=self.image_defaults.width,
                        height=self.image_defaults.height,
                        seed=case.seed,
                        draft_mode=case.draft_mode,
                    )
                )
                vid_gen = self.video_generators[case.provider_key]
                out_path = artifacts_dir / f"{scenario.scenario_id}_{case.case_id}.mp4"
                vres = vid_gen.generate_video(
                    VideoGenerationRequest(
                        shot_id=shot.shot_id,
                        prompt=shot.image_prompt or shot.visual_description,
                        motion_prompt=shot.motion_prompt,
                        output_path=out_path,
                        keyframe_image=kf_path,
                        duration_sec=shot.intended_duration_sec,
                        width=self.image_defaults.width,
                        height=self.image_defaults.height,
                        seed=case.seed,
                        draft_mode=case.draft_mode,
                    )
                )
                latency_ms = max(0, round((time.monotonic() - started) * 1000))
                est_cost = vres.parameters.get("estimated_cost_usd")
                rec = BenchmarkOperationalRecord(
                    case_id=case.case_id,
                    scenario_id=scenario.scenario_id,
                    stage=case.stage,
                    provider_key=case.provider_key,
                    provider=vres.provider,
                    model=vres.model or "unknown",
                    revision=vres.revision,
                    status="succeeded",
                    cache_status="miss",
                    latency_ms=latency_ms,
                    measured_latency=True,
                    cost_basis=vres.cost_basis,
                    estimated_cost_usd=(
                        float(est_cost) if isinstance(est_cost, int | float) else None
                    ),
                    artifact_filename=f"artifacts/{out_path.name}",
                    artifact_sha256=_sha256_file(vres.video_path),
                    parameters=vres.parameters,
                    comparability_note=case.comparability_note,
                )
            else:
                mus_gen = self.music_generators[case.provider_key]
                mus_dir = artifacts_dir / f"{scenario.scenario_id}_{case.case_id}"
                mres = mus_gen.generate_candidates(
                    MusicGenerationRequest(
                        project_id=storyboard.project.project_id,
                        mode=storyboard.music.mode,
                        mood=storyboard.music.mood,
                        style=storyboard.music.style,
                        target_duration_sec=storyboard.music.target_duration_sec,
                        output_dir=mus_dir,
                        instruments=tuple(storyboard.music.instruments),
                        tempo_bpm=storyboard.music.tempo_bpm,
                        key=storyboard.music.key,
                        candidate_count=1,
                        seed=case.seed,
                    )
                )
                cand = mres.candidates[0]
                if cand.status != "succeeded":
                    raise RuntimeError(cand.error or "Music candidate failed")
                latency_ms = max(0, round((time.monotonic() - started) * 1000))
                est_cost = cand.parameters.get("estimated_cost_usd")
                rel_name = f"artifacts/{mus_dir.name}/{cand.audio_path.name}"
                rec = BenchmarkOperationalRecord(
                    case_id=case.case_id,
                    scenario_id=scenario.scenario_id,
                    stage=case.stage,
                    provider_key=case.provider_key,
                    provider=cand.provider,
                    model=cand.model,
                    revision=cand.revision,
                    status="succeeded",
                    cache_status="miss",
                    latency_ms=latency_ms,
                    measured_latency=True,
                    cost_basis=mres.cost_basis,
                    estimated_cost_usd=(
                        float(est_cost) if isinstance(est_cost, int | float) else None
                    ),
                    artifact_filename=rel_name,
                    artifact_sha256=_sha256_file(cand.audio_path),
                    parameters=cand.parameters,
                    comparability_note=case.comparability_note,
                )

            if use_cache and rec.artifact_filename is not None:
                case_cache_dir.mkdir(parents=True, exist_ok=True)
                src_art = benchmark_dir / rec.artifact_filename
                shutil.copy2(src_art, case_cache_dir / src_art.name)
                _atomic_write_json(cached_meta_path, rec.to_dict())
            return rec
        except Exception as exc:
            latency_ms = max(0, round((time.monotonic() - started) * 1000))
            return BenchmarkOperationalRecord(
                case_id=case.case_id,
                scenario_id=scenario.scenario_id,
                stage=case.stage,
                provider_key=case.provider_key,
                provider="unknown",
                model="unknown",
                revision=None,
                status="failed",
                cache_status="miss",
                latency_ms=latency_ms,
                measured_latency=True,
                cost_basis="not-applicable",
                estimated_cost_usd=None,
                artifact_filename=None,
                artifact_sha256=None,
                error=str(exc),
                comparability_note=case.comparability_note,
            )
