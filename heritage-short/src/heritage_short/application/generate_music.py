from __future__ import annotations

import json
import shutil
import wave
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from heritage_short.application.ports.music_selection import (
    MusicCandidateSet,
    MusicSelectionStorePort,
    PersistedMusicCandidate,
    PersistedMusicSelection,
)
from heritage_short.application.ports.workflow_engine import (
    PermanentTaskError,
    WorkflowEnginePort,
    WorkflowExecutionRequest,
    WorkflowExecutionResult,
    WorkflowTaskContext,
    WorkflowTaskHandler,
    WorkflowTaskOutput,
)
from heritage_short.domain.models import Storyboard
from heritage_short.ports.music_generator import (
    MusicGenerationRequest,
    MusicGeneratorPort,
)


@dataclass(frozen=True)
class MusicGenerationDefaults:
    provider: str = "mock"
    candidate_count: int = 3
    default_seed: int | None = 42
    volume: float = 0.35
    fade_in_sec: float = 0.5
    fade_out_sec: float = 1.0
    allow_default_selection: bool = True


def validate_audio_file(path: Path) -> tuple[bool, float, int, int, str | None]:
    """Validate an audio artifact; returns (is_valid, duration_sec, sample_rate, channels, err)."""
    if not path.exists() or not path.is_file():
        return False, 0.0, 0, 0, f"Audio file missing: {path}"
    if path.stat().st_size == 0:
        return False, 0.0, 0, 0, f"Audio file is empty: {path}"
    if path.suffix.lower() == ".wav":
        try:
            with wave.open(str(path), "rb") as wf:
                channels = wf.getnchannels()
                sample_rate = wf.getframerate()
                nframes = wf.getnframes()
                if channels < 1 or sample_rate <= 0 or nframes <= 0:
                    return False, 0.0, sample_rate, channels, "Invalid WAV stream parameters."
                return True, nframes / float(sample_rate), sample_rate, channels, None
        except Exception as exc:
            return False, 0.0, 0, 0, f"Invalid WAV file '{path.name}': {exc}"
    return True, 0.0, 0, 0, None


class GenerateMusicCandidatesTaskHandler:
    """Workflow task handler for generating multiple instrumental music candidates."""

    def __init__(
        self,
        music_generator: MusicGeneratorPort,
        defaults: MusicGenerationDefaults,
        audio_validator: Callable[[Path], tuple[bool, float, int, int, str | None]] | None = None,
    ) -> None:
        self.music_generator = music_generator
        self.defaults = defaults
        self.audio_validator = audio_validator or validate_audio_file

    def __call__(self, context: WorkflowTaskContext) -> WorkflowTaskOutput:
        storyboard = context.storyboard
        ordered_shots = sorted(storyboard.shots, key=lambda s: s.sequence)
        shot_cues = tuple(
            (shot.shot_id, shot.music_cue)
            for shot in ordered_shots
            if shot.music_cue is not None
        )
        candidates_dir = context.staging_dir / "candidates"
        result = self.music_generator.generate_candidates(
            MusicGenerationRequest(
                project_id=storyboard.project.project_id,
                mode=storyboard.music.mode,
                mood=storyboard.music.mood,
                style=storyboard.music.style,
                target_duration_sec=storyboard.music.target_duration_sec,
                output_dir=candidates_dir,
                instruments=tuple(storyboard.music.instruments),
                tempo_bpm=storyboard.music.tempo_bpm,
                key=storyboard.music.key,
                lyrics=storyboard.music.lyrics,
                shot_music_cues=shot_cues,
                candidate_count=self.defaults.candidate_count,
                seed=self.defaults.default_seed,
            )
        )

        now = datetime.now(UTC).isoformat()
        persisted_items: list[dict[str, Any]] = []
        output_paths: list[Path] = []
        valid_count = 0

        for cand in result.candidates:
            if cand.status == "succeeded":
                is_valid, measured_dur, sr, ch, err = self.audio_validator(cand.audio_path)
                validation_status = "valid" if is_valid else "invalid"
                final_status = "succeeded" if is_valid else "failed"
                final_error = err if not is_valid else cand.error
                duration = measured_dur if measured_dur > 0 else cand.duration_sec
                sample_rate = sr if sr > 0 else cand.sample_rate
                channels = ch if ch > 0 else cand.channels
                if is_valid:
                    valid_count += 1
                    output_paths.append(cand.audio_path)
            else:
                validation_status = "invalid"
                final_status = "failed"
                final_error = cand.error or "Candidate generation failed"
                duration = cand.duration_sec
                sample_rate = cand.sample_rate
                channels = cand.channels

            persisted_items.append(
                {
                    "candidate_id": cand.candidate_id,
                    "run_id": context.run_id,
                    "task_id": context.task.task_id,
                    "fingerprint": context.fingerprint,
                    "audio_filename": cand.audio_path.name,
                    "audio_path": str(cand.audio_path),
                    "audio_format": cand.audio_format,
                    "duration_sec": round(duration, 3),
                    "sample_rate": sample_rate,
                    "channels": channels,
                    "provider": cand.provider,
                    "model": cand.model,
                    "revision": cand.revision,
                    "seed": cand.seed,
                    "parameters": cand.parameters,
                    "status": final_status,
                    "validation_status": validation_status,
                    "created_at": now,
                    "error": final_error,
                    "limitations": list(cand.limitations),
                }
            )

        if valid_count == 0:
            raise PermanentTaskError(
                "Music candidate generation produced zero valid audio candidates."
            )

        manifest_path = context.staging_dir / "music_candidates.json"
        manifest_payload: dict[str, Any] = {
            "project_id": storyboard.project.project_id,
            "run_id": context.run_id,
            "task_id": context.task.task_id,
            "fingerprint": context.fingerprint,
            "provider": result.provider,
            "model": result.model,
            "revision": result.revision,
            "latency_ms": result.latency_ms,
            "cost_basis": result.cost_basis,
            "created_at": now,
            "candidates": persisted_items,
        }
        manifest_path.write_text(
            json.dumps(manifest_payload, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        output_paths.append(manifest_path)

        return WorkflowTaskOutput(
            output_paths=tuple(output_paths),
            metadata=manifest_payload,
            input_summary={
                "project_id": storyboard.project.project_id,
                "provider": result.provider,
                "candidate_count": len(persisted_items),
                "valid_count": valid_count,
            },
        )


class SelectMusicCandidateTaskHandler:
    """Workflow task handler resolving and validating the selected music candidate."""

    def __init__(
        self,
        selection_store: MusicSelectionStorePort | None = None,
        *,
        allow_default_selection: bool = True,
    ) -> None:
        self.selection_store = selection_store
        self.allow_default_selection = allow_default_selection

    def __call__(self, context: WorkflowTaskContext) -> WorkflowTaskOutput:
        upstream_paths = context.upstream_artifacts.get("global.generate_music_candidates", ())
        manifest_path = next(
            (p for p in upstream_paths if p.name == "music_candidates.json" and p.exists()),
            None,
        )
        if manifest_path is None:
            raise PermanentTaskError(
                "Missing music_candidates.json from global.generate_music_candidates."
            )

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        candidates = list(manifest.get("candidates", []))
        project_id = context.storyboard.project.project_id

        explicit_selection = (
            self.selection_store.load_selection(project_id)
            if self.selection_store is not None
            else None
        )

        chosen: dict[str, Any] | None = None
        selection_mode: str
        reason: str | None = None

        if explicit_selection is not None:
            current_fp = str(manifest.get("fingerprint", ""))
            if (
                explicit_selection.candidates_fingerprint is not None
                and explicit_selection.candidates_fingerprint != current_fp
            ):
                raise PermanentTaskError(
                    f"Explicit music selection '{explicit_selection.candidate_id}' is stale "
                    f"(selected for fingerprint '{explicit_selection.candidates_fingerprint}', "
                    f"current candidates fingerprint is '{current_fp}'). "
                    "Run select-music again to choose from the regenerated candidates."
                )
            selection_mode = explicit_selection.selection_mode
            reason = explicit_selection.reason
            chosen = next(
                (c for c in candidates if c.get("candidate_id") == explicit_selection.candidate_id),
                None,
            )
            if chosen is None:
                raise PermanentTaskError(
                    f"Selected music candidate '{explicit_selection.candidate_id}' "
                    "does not exist in generated candidates."
                )
            if chosen.get("status") != "succeeded" or chosen.get("validation_status") != "valid":
                raise PermanentTaskError(
                    f"Selected music candidate '{explicit_selection.candidate_id}' "
                    "is unusable or failed validation."
                )
        else:
            if not self.allow_default_selection:
                raise PermanentTaskError(
                    "No music candidate has been selected and default selection is disabled."
                )
            selection_mode = "deterministic_default_first_valid"
            chosen = next(
                (
                    c
                    for c in candidates
                    if c.get("status") == "succeeded" and c.get("validation_status") == "valid"
                ),
                None,
            )
            if chosen is None:
                raise PermanentTaskError("No valid music candidate available for selection.")

        audio_filename = str(chosen["audio_filename"])
        source_audio = next(
            (p for p in upstream_paths if p.name == audio_filename and p.exists()),
            None,
        )
        if source_audio is None:
            raise PermanentTaskError(
                f"Published audio file '{audio_filename}' missing for candidate "
                f"'{chosen['candidate_id']}'."
            )
        is_valid, duration_sec, sr, ch, err = validate_audio_file(source_audio)
        if not is_valid:
            raise PermanentTaskError(
                f"Selected candidate audio '{source_audio}' failed validation: {err}"
            )

        staged_audio = context.staging_dir / f"selected_music{source_audio.suffix}"
        shutil.copy2(source_audio, staged_audio)

        selection_manifest_path = context.staging_dir / "selected_music.json"
        selection_payload: dict[str, Any] = {
            "project_id": project_id,
            "candidate_id": chosen["candidate_id"],
            "selection_mode": selection_mode,
            "reason": reason,
            "audio_path": str(staged_audio),
            "source_audio_path": str(source_audio),
            "audio_format": chosen.get("audio_format", source_audio.suffix.lstrip(".")),
            "duration_sec": round(duration_sec or float(chosen.get("duration_sec", 0.0)), 3),
            "sample_rate": sr or chosen.get("sample_rate", 0),
            "channels": ch or chosen.get("channels", 0),
            "provider": chosen.get("provider"),
            "model": chosen.get("model"),
            "revision": chosen.get("revision"),
            "seed": chosen.get("seed"),
            "fingerprint": context.fingerprint,
            "limitations": list(chosen.get("limitations", ())),
        }
        selection_manifest_path.write_text(
            json.dumps(selection_payload, indent=2, sort_keys=True),
            encoding="utf-8",
        )

        return WorkflowTaskOutput(
            output_paths=(staged_audio, selection_manifest_path),
            metadata=selection_payload,
            input_summary={
                "candidate_id": chosen["candidate_id"],
                "selection_mode": selection_mode,
            },
        )


@dataclass(frozen=True)
class MusicRunOutput:
    run_id: str
    status: str
    resumed: bool
    succeeded_count: int
    cached_count: int
    failed_count: int
    excluded_count: int
    selected_candidate_id: str | None = None
    selected_audio_path: str | None = None
    selection_mode: str | None = None
    candidates: tuple[PersistedMusicCandidate, ...] = field(default_factory=tuple)
    warnings: tuple[str, ...] = ()

    def to_display_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "status": self.status,
            "resumed": self.resumed,
            "succeeded_count": self.succeeded_count,
            "cached_count": self.cached_count,
            "failed_count": self.failed_count,
            "excluded_count": self.excluded_count,
            "selected_candidate_id": self.selected_candidate_id,
            "selected_audio_path": self.selected_audio_path,
            "selection_mode": self.selection_mode,
            "candidates": [
                {
                    "candidate_id": c.candidate_id,
                    "status": c.status,
                    "validation_status": c.validation_status,
                    "duration_sec": c.duration_sec,
                    "provider": c.provider,
                    "model": c.model,
                    "audio_path": c.audio_path,
                    "limitations": list(c.limitations),
                }
                for c in self.candidates
            ],
            "warnings": list(self.warnings),
        }


class GenerateMusicUseCase:
    """Executes music candidate generation and candidate selection via the workflow engine."""

    def __init__(
        self,
        workflow_engine: WorkflowEnginePort,
        music_generator: MusicGeneratorPort,
        selection_store: MusicSelectionStorePort,
        defaults: MusicGenerationDefaults | None = None,
        audio_validator: Callable[[Path], tuple[bool, float, int, int, str | None]] | None = None,
    ) -> None:
        self.workflow_engine = workflow_engine
        self.music_generator = music_generator
        self.selection_store = selection_store
        self.defaults = defaults or MusicGenerationDefaults()
        self.audio_validator = audio_validator

    def run(
        self,
        storyboard: Storyboard,
        *,
        target_stages: Sequence[str] | None = None,
        force: bool = False,
        resume_run_id: str | None = None,
    ) -> MusicRunOutput:
        gen_handler = GenerateMusicCandidatesTaskHandler(
            music_generator=self.music_generator,
            defaults=self.defaults,
            audio_validator=self.audio_validator,
        )
        select_handler = SelectMusicCandidateTaskHandler(
            selection_store=self.selection_store,
            allow_default_selection=self.defaults.allow_default_selection,
        )
        handlers: dict[str, WorkflowTaskHandler] = {
            "validate_storyboard": self._validate_handler,
            "generate_music_candidates": gen_handler,
            "select_music_candidate": select_handler,
        }
        effective_stages = (
            tuple(target_stages)
            if target_stages is not None
            else ("generate_music_candidates", "select_music_candidate")
        )
        try:
            result: WorkflowExecutionResult = self.workflow_engine.execute(
                WorkflowExecutionRequest(
                    storyboard=storyboard,
                    task_handlers=handlers,
                    max_concurrency=1,
                    target_stages=effective_stages,
                    force=force,
                    resume_run_id=resume_run_id,
                )
            )
        finally:
            self.music_generator.release()

        persisted_candidates: tuple[PersistedMusicCandidate, ...] = ()
        gen_rec = result.get_task("global.generate_music_candidates")
        if gen_rec is not None and gen_rec.output_paths:
            manifest_path = next(
                (p for p in gen_rec.output_paths if p.name == "music_candidates.json"),
                None,
            )
            if manifest_path is not None and manifest_path.exists():
                raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                published_by_name = {p.name: p for p in gen_rec.output_paths}
                items: list[PersistedMusicCandidate] = []
                for item in raw_manifest.get("candidates", []):
                    fname = str(item.get("audio_filename", ""))
                    pub_path = published_by_name.get(fname)
                    audio_str = str(pub_path) if pub_path is not None else str(item["audio_path"])
                    items.append(
                        PersistedMusicCandidate(
                            candidate_id=str(item["candidate_id"]),
                            run_id=str(item["run_id"]),
                            task_id=str(item["task_id"]),
                            fingerprint=str(item["fingerprint"]),
                            audio_path=audio_str,
                            audio_format=str(item["audio_format"]),
                            duration_sec=float(item["duration_sec"]),
                            sample_rate=int(item["sample_rate"]),
                            channels=int(item["channels"]),
                            provider=str(item["provider"]),
                            model=str(item["model"]),
                            revision=item.get("revision"),
                            seed=item.get("seed"),
                            parameters=dict(item.get("parameters", {})),
                            status=item["status"],
                            validation_status=item["validation_status"],
                            created_at=str(item["created_at"]),
                            error=item.get("error"),
                            limitations=tuple(item.get("limitations", ())),
                        )
                    )
                persisted_candidates = tuple(items)
                self.selection_store.save_candidates(
                    MusicCandidateSet(
                        project_id=storyboard.project.project_id,
                        run_id=result.run_id,
                        fingerprint=str(raw_manifest.get("fingerprint", "")),
                        updated_at=datetime.now(UTC).isoformat(),
                        candidates=persisted_candidates,
                    )
                )

        selected_candidate_id: str | None = None
        selected_audio_path: str | None = None
        selection_mode: str | None = None
        sel_rec = result.get_task("global.select_music_candidate")
        if sel_rec is not None and sel_rec.output_paths:
            sel_manifest = next(
                (p for p in sel_rec.output_paths if p.name == "selected_music.json"),
                None,
            )
            if sel_manifest is not None and sel_manifest.exists():
                sel_data = json.loads(sel_manifest.read_text(encoding="utf-8"))
                selected_candidate_id = sel_data.get("candidate_id")
                selection_mode = sel_data.get("selection_mode")
            sel_audio = next(
                (
                    p
                    for p in sel_rec.output_paths
                    if p.name.startswith("selected_music.") and p.suffix != ".json"
                ),
                None,
            )
            if sel_audio is not None:
                selected_audio_path = str(sel_audio)

        return MusicRunOutput(
            run_id=result.run_id,
            status=result.status,
            resumed=result.resumed,
            succeeded_count=result.succeeded_count,
            cached_count=result.cached_count,
            failed_count=result.failed_count,
            excluded_count=result.excluded_count,
            selected_candidate_id=selected_candidate_id,
            selected_audio_path=selected_audio_path,
            selection_mode=selection_mode,
            candidates=persisted_candidates,
            warnings=result.warnings,
        )

    def list_candidates(self, storyboard: Storyboard) -> dict[str, Any]:
        project_id = storyboard.project.project_id
        candidate_set = self.selection_store.load_candidates(project_id)
        selection = self.selection_store.load_selection(project_id)
        selected_id = selection.candidate_id if selection is not None else None
        if candidate_set is None:
            return {
                "project_id": project_id,
                "selected_candidate_id": selected_id,
                "selection_mode": selection.selection_mode if selection is not None else None,
                "candidates": [],
            }
        return {
            "project_id": project_id,
            "run_id": candidate_set.run_id,
            "selected_candidate_id": selected_id,
            "selection_mode": selection.selection_mode if selection is not None else None,
            "candidates": [
                {
                    "candidate_id": c.candidate_id,
                    "status": c.status,
                    "validation_status": c.validation_status,
                    "duration_sec": c.duration_sec,
                    "provider": c.provider,
                    "model": c.model,
                    "audio_path": c.audio_path,
                    "selected": c.candidate_id == selected_id,
                    "error": c.error,
                    "limitations": list(c.limitations),
                }
                for c in candidate_set.candidates
            ],
        }

    def select_candidate(
        self,
        storyboard: Storyboard,
        candidate_id: str,
        *,
        reason: str | None = None,
    ) -> PersistedMusicSelection:
        project_id = storyboard.project.project_id
        candidate_set = self.selection_store.load_candidates(project_id)
        if candidate_set is None:
            raise ValueError(
                f"No generated music candidates found for project '{project_id}'. "
                "Run generate-music first."
            )
        target = next(
            (c for c in candidate_set.candidates if c.candidate_id == candidate_id),
            None,
        )
        if target is None:
            raise ValueError(
                f"Music candidate '{candidate_id}' not found for project '{project_id}'."
            )
        if not target.is_usable:
            raise ValueError(
                f"Music candidate '{candidate_id}' is not usable "
                f"(status={target.status}, validation={target.validation_status})."
            )
        audio_path = Path(target.audio_path)
        is_valid, _dur, _sr, _ch, err = validate_audio_file(audio_path)
        if not is_valid:
            raise ValueError(
                f"Music candidate '{candidate_id}' audio artifact is invalid: {err}"
            )
        selection = PersistedMusicSelection(
            project_id=project_id,
            candidate_id=candidate_id,
            selected_at=datetime.now(UTC).isoformat(),
            selection_mode="explicit_cli",
            candidates_fingerprint=candidate_set.fingerprint,
            reason=reason,
        )
        self.selection_store.save_selection(selection)
        return selection

    @staticmethod
    def _validate_handler(context: WorkflowTaskContext) -> WorkflowTaskOutput:
        report = context.staging_dir / "storyboard_validated.json"
        report.write_text(
            json.dumps(
                {
                    "schema_version": context.storyboard.schema_version,
                    "shot_count": len(context.storyboard.shots),
                },
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        return WorkflowTaskOutput(output_paths=(report,))
