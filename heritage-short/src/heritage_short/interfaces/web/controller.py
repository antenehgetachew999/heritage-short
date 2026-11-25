from __future__ import annotations

import hmac
import json
import secrets
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from heritage_short.bootstrap.wiring import Services, build_services
from heritage_short.domain.errors import DomainValidationError, SchemaValidationError
from heritage_short.interfaces.web.security import (
    WebSecurityError,
    collect_runtime_secrets,
    redact_sensitive_text,
    resolve_confined_path,
    sanitize_identifier,
    sanitize_json_payload,
)

MAX_STORY_PROMPT_CHARS = 10_000
MAX_STORYBOARD_BYTES = 256 * 1024
MAX_ACTIVE_JOBS = 10
MAX_RETAINED_JOBS = 100
ALLOWED_ARTIFACT_EXTENSIONS = frozenset({".mp4", ".wav", ".png", ".srt", ".json"})


class HeritageShortWebController:
    """Thin web controller delegating all operations to Heritage Short use cases."""

    def __init__(self, workspace_root: Path | None = None) -> None:
        self.workspace_root = (workspace_root or Path.cwd()).resolve()
        self.csrf_token = secrets.token_urlsafe(24)
        self._run_lock = threading.Lock()
        self._jobs_lock = threading.Lock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._shutting_down = False
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="heritage-web")

    def get_services(self) -> Services:
        return build_services(self.workspace_root)

    def verify_csrf(self, token: str | None) -> None:
        if not token or not hmac.compare_digest(token, self.csrf_token):
            raise WebSecurityError("Invalid or missing CSRF token.")

    def _secrets(self, services: Services) -> tuple[str, ...]:
        return collect_runtime_secrets(
            (services.settings.video_api_key, services.settings.music_api_key)
        )

    def _sanitize(self, value: Any, services: Services) -> Any:
        return sanitize_json_payload(
            value,
            secrets=self._secrets(services),
            workspace_root=self.workspace_root,
        )

    def sanitize_error_message(self, exc: Exception, services: Services | None = None) -> str:
        secrets_tuple = (
            self._secrets(services) if services is not None else collect_runtime_secrets()
        )
        return redact_sensitive_text(
            str(exc),
            secrets=secrets_tuple,
            workspace_root=self.workspace_root,
        )

    def _runtime_dir(self, services: Services) -> Path:
        return services.settings.resolve_path(
            services.settings.runtime_dir,
            self.workspace_root,
        ).resolve()

    def _draft_approval_status(self, sb_path: Path, services: Services) -> tuple[bool, bool]:
        drafts_root = (self._runtime_dir(services) / "drafts").resolve()
        resolved = sb_path.resolve()
        if not resolved.is_relative_to(drafts_root):
            return False, True
        state = services.film_runner.run_repository.read_storyboard_draft_state(resolved)
        approved = bool(state and state.get("approved"))
        return True, approved

    def list_storyboards(self) -> dict[str, Any]:
        services = self.get_services()
        runtime_dir = self._runtime_dir(services)
        items: list[dict[str, Any]] = []
        seen: set[Path] = set()

        storyboards_dir = self.workspace_root / "storyboards"
        if storyboards_dir.is_dir():
            for candidate in sorted(storyboards_dir.glob("*.json")):
                resolved = candidate.resolve()
                if not resolved.is_relative_to(self.workspace_root) or not resolved.is_file():
                    continue
                seen.add(resolved)
                items.append(
                    {
                        "path": resolved,
                        "is_draft": False,
                        "approved": True,
                    }
                )

        drafts_dir = runtime_dir / "drafts"
        if drafts_dir.is_dir():
            for candidate in sorted(drafts_dir.glob("*/storyboard.json")):
                resolved = candidate.resolve()
                if not resolved.is_relative_to(runtime_dir) or not resolved.is_file():
                    continue
                if resolved in seen:
                    continue
                is_draft, approved = self._draft_approval_status(resolved, services)
                items.append(
                    {
                        "path": resolved,
                        "is_draft": is_draft,
                        "approved": approved,
                    }
                )

        return {"storyboards": self._sanitize(items, services)}

    def get_storyboard_detail(self, raw_path: str) -> dict[str, Any]:
        services = self.get_services()
        sb_path = resolve_confined_path(raw_path, self.workspace_root)
        if not sb_path.is_file() or sb_path.suffix.lower() != ".json":
            raise FileNotFoundError("Storyboard file not found.")
        if sb_path.stat().st_size > MAX_STORYBOARD_BYTES:
            raise WebSecurityError("Storyboard file exceeds maximum allowed size (256 KB).")

        payload = json.loads(sb_path.read_text(encoding="utf-8"))
        is_draft, approved = self._draft_approval_status(sb_path, services)
        return self._sanitize(  # type: ignore[no-any-return]
            {
                "path": sb_path,
                "is_draft": is_draft,
                "approved": approved,
                "storyboard": payload,
            },
            services,
        )

    def create_draft(self, story_prompt: str) -> dict[str, Any]:
        if not isinstance(story_prompt, str):
            raise WebSecurityError("story_prompt must be a string.")
        cleaned = story_prompt.strip()
        if not cleaned:
            raise WebSecurityError("story_prompt must not be empty.")
        if len(cleaned) > MAX_STORY_PROMPT_CHARS:
            raise WebSecurityError(
                f"story_prompt exceeds maximum length of {MAX_STORY_PROMPT_CHARS} characters."
            )

        services = self.get_services()
        draft_out = services.draft_generator.run(cleaned)
        return self._sanitize(draft_out.to_display_dict(), services)  # type: ignore[no-any-return]

    def validate_storyboard(self, raw_path: str) -> dict[str, Any]:
        services = self.get_services()
        sb_path = resolve_confined_path(raw_path, self.workspace_root)
        if not sb_path.is_file():
            raise FileNotFoundError("Storyboard file not found.")
        if sb_path.stat().st_size > MAX_STORYBOARD_BYTES:
            raise WebSecurityError("Storyboard file exceeds maximum allowed size (256 KB).")

        result = services.validator.validate_file(sb_path)
        return self._sanitize(  # type: ignore[no-any-return]
            {
                "valid": True,
                "path": sb_path,
                "project_id": result.storyboard.project.project_id,
                "title": result.storyboard.project.title,
                "shot_count": len(result.storyboard.shots),
            },
            services,
        )

    def save_storyboard(self, raw_path: str, storyboard_payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(storyboard_payload, dict):
            raise WebSecurityError("storyboard must be a JSON object.")
        services = self.get_services()
        sb_path = resolve_confined_path(raw_path, self.workspace_root)
        storyboards_root = (self.workspace_root / "storyboards").resolve()
        drafts_root = (self._runtime_dir(services) / "drafts").resolve()
        if not (sb_path.is_relative_to(storyboards_root) or sb_path.is_relative_to(drafts_root)):
            raise WebSecurityError(
                "Edits may only be saved inside storyboards/ or runtime drafts/."
            )
        if sb_path.suffix.lower() != ".json":
            raise WebSecurityError("Storyboard file must have a .json extension.")

        serialized = json.dumps(storyboard_payload, indent=2)
        if len(serialized.encode("utf-8")) > MAX_STORYBOARD_BYTES:
            raise WebSecurityError("Storyboard payload exceeds maximum allowed size (256 KB).")

        services.validator.validate_schema(storyboard_payload)
        storyboard = services.validator.validate_domain(storyboard_payload)

        sb_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = sb_path.with_suffix(".json.tmp")
        temp_path.write_text(serialized + "\n", encoding="utf-8")
        temp_path.replace(sb_path)

        return self._sanitize(  # type: ignore[no-any-return]
            {
                "saved": True,
                "path": sb_path,
                "project_id": storyboard.project.project_id,
            },
            services,
        )

    def approve_draft(self, raw_path: str) -> dict[str, Any]:
        services = self.get_services()
        sb_path = resolve_confined_path(raw_path, self.workspace_root)
        if not sb_path.is_file():
            raise FileNotFoundError("Draft storyboard file not found.")
        approval_out = services.draft_approver.run(sb_path)
        return self._sanitize(approval_out.to_display_dict(), services)  # type: ignore[no-any-return]

    def plan_and_estimate(self, raw_path: str) -> dict[str, Any]:
        services = self.get_services()
        sb_path = resolve_confined_path(raw_path, self.workspace_root)
        if not sb_path.is_file():
            raise FileNotFoundError("Storyboard file not found.")

        validation = services.validator.validate_file(sb_path)
        plan_out = services.planner.build(validation.storyboard, sb_path)
        is_draft, approved = self._draft_approval_status(sb_path, services)

        providers = {
            "speech": services.settings.speech_provider,
            "image": services.settings.image_provider,
            "video": services.settings.video_provider,
            "music": services.settings.music_provider,
        }
        non_mock_providers = sorted(k for k, v in providers.items() if v != "mock")
        estimated_cost_usd = 0.0 if not non_mock_providers else round(
            plan_out.provider_calls * 0.05, 2
        )

        payload = plan_out.to_display_dict()
        payload["approved"] = approved
        payload["is_draft"] = is_draft
        payload["resource_estimate"] = {
            "is_estimate": True,
            "providers": providers,
            "estimated_provider_calls": plan_out.provider_calls,
            "cache_hits": plan_out.cache_hits,
            "cache_misses": plan_out.cache_misses,
            "estimated_cost_usd": estimated_cost_usd,
            "note": (
                "Offline mock mode (no external charges)."
                if not non_mock_providers
                else "Pre-run estimate only; actual provider billing depends on external usage."
            ),
        }
        return self._sanitize(payload, services)  # type: ignore[no-any-return]

    def start_run(
        self,
        raw_path: str,
        *,
        use_generated_keyframes: bool = False,
        use_generated_videos: bool = False,
        use_generated_music: bool = False,
        final_export: bool = False,
    ) -> dict[str, Any]:
        services = self.get_services()
        sb_path = resolve_confined_path(raw_path, self.workspace_root)
        if not sb_path.is_file():
            raise FileNotFoundError("Storyboard file not found.")

        validation = services.validator.validate_file(sb_path)
        # Enforce the human approval gate before queueing any generation or export work.
        services.film_runner.run_repository.assert_storyboard_approved_for_film(sb_path)

        job_id = f"job_{uuid.uuid4().hex[:12]}"
        with self._jobs_lock:
            if self._shutting_down:
                raise RuntimeError("Server is shutting down; cannot queue new runs.")
            active_count = sum(
                1 for item in self._jobs.values() if item["status"] in {"queued", "running"}
            )
            if active_count >= MAX_ACTIVE_JOBS:
                raise RuntimeError(
                    "Too many active or queued runs; please wait for current runs to finish."
                )
            self._prune_completed_jobs_locked()
            self._jobs[job_id] = {
                "job_id": job_id,
                "status": "queued",
                "final_export": final_export,
                "project_id": validation.storyboard.project.project_id,
                "result": None,
                "error": None,
            }

        try:
            self._executor.submit(
                self._execute_run_job,
                job_id,
                sb_path,
                use_generated_keyframes,
                use_generated_videos,
                use_generated_music,
                final_export,
            )
        except Exception:
            with self._jobs_lock:
                self._jobs.pop(job_id, None)
            raise
        return {"job_id": job_id, "status": "queued"}

    def _prune_completed_jobs_locked(self) -> None:
        if len(self._jobs) < MAX_RETAINED_JOBS:
            return
        completed_ids = [
            jid
            for jid, item in self._jobs.items()
            if item["status"] in {"succeeded", "failed"}
        ]
        excess = len(self._jobs) - MAX_RETAINED_JOBS + 1
        for jid in completed_ids[:excess]:
            self._jobs.pop(jid, None)

    def _execute_run_job(
        self,
        job_id: str,
        sb_path: Path,
        use_generated_keyframes: bool,
        use_generated_videos: bool,
        use_generated_music: bool,
        final_export: bool,
    ) -> None:
        services: Services | None = None
        with self._run_lock:
            with self._jobs_lock:
                self._jobs[job_id]["status"] = "running"
            try:
                services = self.get_services()
                validation = services.validator.validate_file(sb_path)
                services.film_runner.run_repository.assert_storyboard_approved_for_film(sb_path)
                if final_export:
                    export_out = services.export_runner.run(validation.storyboard)
                    result_payload = self._sanitize(export_out.to_display_dict(), services)
                else:
                    film_out = services.film_runner.run(
                        validation.storyboard,
                        sb_path,
                        use_generated_keyframes=use_generated_keyframes,
                        use_generated_videos=use_generated_videos,
                        use_generated_music=use_generated_music,
                    )
                    result_payload = self._sanitize(film_out.to_display_dict(), services)
                with self._jobs_lock:
                    self._jobs[job_id]["status"] = "succeeded"
                    self._jobs[job_id]["result"] = result_payload
            except Exception as exc:
                safe_error = self.sanitize_error_message(exc, services)
                with self._jobs_lock:
                    self._jobs[job_id]["status"] = "failed"
                    self._jobs[job_id]["error"] = safe_error

    def get_job(self, job_id: str) -> dict[str, Any]:
        clean_id = sanitize_identifier(job_id, label="job_id")
        with self._jobs_lock:
            job = self._jobs.get(clean_id)
            if job is None:
                raise KeyError(f"Unknown job: {clean_id}")
            return dict(job)

    def get_run_status(self, run_id: str) -> dict[str, Any]:
        clean_id = sanitize_identifier(run_id, label="run_id")
        services = self.get_services()
        runtime_dir = self._runtime_dir(services)
        run_dir = resolve_confined_path(f"runs/{clean_id}", runtime_dir)

        for filename in ("workflow_state.json", "run_summary.json", "manifest.json"):
            candidate = run_dir / filename
            if candidate.is_file():
                data = json.loads(candidate.read_text(encoding="utf-8"))
                return self._sanitize(  # type: ignore[no-any-return]
                    {
                        "run_id": clean_id,
                        "source": filename,
                        "data": data,
                    },
                    services,
                )
        raise FileNotFoundError(f"Run not found: {clean_id}")

    def resolve_artifact_for_preview(self, raw_path: str) -> Path:
        services = self.get_services()
        runtime_dir = self._runtime_dir(services)

        candidate = Path(raw_path.strip())
        resolved: Path
        if not candidate.is_absolute():
            ws_candidate = resolve_confined_path(raw_path, self.workspace_root)
            if ws_candidate.is_file():
                if not ws_candidate.is_relative_to(runtime_dir):
                    raise WebSecurityError(
                        "Access denied: artifact must reside inside runtime_dir."
                    )
                resolved = ws_candidate
            else:
                resolved = resolve_confined_path(raw_path, runtime_dir)
        else:
            resolved = resolve_confined_path(raw_path, runtime_dir)

        if not resolved.is_relative_to(runtime_dir):
            raise WebSecurityError("Access denied: artifact must reside inside runtime_dir.")
        if not resolved.is_file():
            raise FileNotFoundError("Artifact file not found.")
        if resolved.suffix.lower() not in ALLOWED_ARTIFACT_EXTENSIONS:
            raise WebSecurityError("Unsupported artifact file type for preview.")
        return resolved

    def shutdown(self) -> None:
        with self._jobs_lock:
            self._shutting_down = True
        self._executor.shutdown(wait=True, cancel_futures=True)
        with self._jobs_lock:
            for item in self._jobs.values():
                if item["status"] == "queued":
                    item["status"] = "failed"
                    item["error"] = "Server shutting down before job started."


__all__ = [
    "ALLOWED_ARTIFACT_EXTENSIONS",
    "DomainValidationError",
    "HeritageShortWebController",
    "MAX_ACTIVE_JOBS",
    "MAX_RETAINED_JOBS",
    "MAX_STORYBOARD_BYTES",
    "MAX_STORY_PROMPT_CHARS",
    "SchemaValidationError",
]
