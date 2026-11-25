from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from heritage_short.application.ports.workflow_engine import WorkflowDryRunRequest
from heritage_short.application.ports.workflow_state import WorkflowStateError
from heritage_short.bootstrap.wiring import build_services
from heritage_short.domain.errors import DomainValidationError, SchemaValidationError
from heritage_short.domain.models import Storyboard
from heritage_short.domain.references import (
    STYLE_REFERENCE_TASK_ID,
    character_reference_task_id,
    resolve_shot_characters,
)

app = typer.Typer(help="Heritage Short CLI")
DEFAULT_STORYBOARD_PATH = Path("storyboard.json")


def _print_json(payload: dict) -> None:
    typer.echo(json.dumps(payload, indent=2, sort_keys=True))


@app.command("validate")
def validate_command(storyboard_path: Path) -> None:
    services = build_services()
    try:
        result = services.validator.validate_file(storyboard_path)
        services.logger.append(
            {
                "event": "validate",
                "status": "success",
                "storyboard_path": str(storyboard_path),
                "run_id": None,
                "provider_calls": 0,
                "schema_version": result.storyboard.schema_version,
            }
        )
        typer.echo("Storyboard validation succeeded.")
    except (SchemaValidationError, DomainValidationError) as exc:
        services.logger.append(
            {
                "event": "validate",
                "status": "failure",
                "storyboard_path": str(storyboard_path),
                "run_id": None,
                "provider_calls": 0,
                "error": str(exc),
            }
        )
        typer.echo(f"Validation failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc


def _parse_plan_options(
    args: list[str],
    *,
    storyboard: Storyboard | None = None,
) -> WorkflowDryRunRequest | None:
    if not args:
        return None
    stages: list[str] = []
    shots: list[str] = []
    characters: list[str] = []
    style_reference = False
    force = False
    resume_run_id: str | None = None
    idx = 0
    while idx < len(args):
        token = args[idx]
        if token in ("--stage", "--shot", "--character", "--resume-run-id"):
            if idx + 1 >= len(args):
                raise ValueError(f"Option {token} requires a value.")
            value = args[idx + 1]
            if token == "--stage":
                stages.append(value)
            elif token == "--shot":
                shots.append(value)
            elif token == "--character":
                characters.append(value)
            else:
                resume_run_id = value
            idx += 2
        elif token == "--style-reference":
            style_reference = True
            idx += 1
        elif token == "--force":
            force = True
            idx += 1
        else:
            raise ValueError(f"Unknown option for plan: {token}")

    force_task_ids: list[str] = []
    if style_reference and force:
        force_task_ids.append(STYLE_REFERENCE_TASK_ID)
    if characters:
        known_chars = (
            {c.character_id for c in storyboard.characters} if storyboard is not None else None
        )
        for cid in characters:
            if known_chars is not None and cid not in known_chars:
                raise ValueError(f"Unknown character_id: {cid}")
            if force:
                force_task_ids.append(character_reference_task_id(cid))
        if not shots and storyboard is not None and "prepare_reference_sheet" not in stages:
            affected = [
                shot.shot_id
                for shot in storyboard.shots
                if any(
                    c.character_id in characters
                    for c in resolve_shot_characters(storyboard, shot)
                )
            ]
            if affected:
                shots.extend(affected)
            elif not stages:
                stages.append("prepare_reference_sheet")

    return WorkflowDryRunRequest(
        target_stages=stages or None,
        target_shots=shots or None,
        force=force,
        force_task_ids=tuple(dict.fromkeys(force_task_ids)),
        resume_run_id=resume_run_id,
    )


@app.command(
    "plan",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
    help=(
        "Validate storyboard and build a dry-run DAG plan. Supports --stage, --shot, "
        "--character, --style-reference, --force, and --resume-run-id."
    ),
)
def plan_command(storyboard_path: Path, ctx: typer.Context) -> None:
    services = build_services()
    try:
        result = services.validator.validate_file(storyboard_path)
        dry_run_request = _parse_plan_options(list(ctx.args), storyboard=result.storyboard)
        plan = services.planner.build(
            result.storyboard,
            storyboard_path,
            dry_run_request=dry_run_request,
        )
        services.logger.append(
            {
                "event": "plan",
                "status": "success",
                "storyboard_path": str(storyboard_path),
                "run_id": plan.run_id,
                "provider_calls": 0,
                "planned_artifacts_count": plan.planned_artifacts_count,
                "task_count": plan.task_count,
            }
        )
        _print_json(plan.to_display_dict())
    except (SchemaValidationError, DomainValidationError, ValueError, WorkflowStateError) as exc:
        services.logger.append(
            {
                "event": "plan",
                "status": "failure",
                "storyboard_path": str(storyboard_path),
                "run_id": None,
                "provider_calls": 0,
                "error": str(exc),
            }
        )
        typer.echo(f"Planning failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@app.command("generate-draft")
def generate_draft_command(story_input: str, language: str = "en") -> None:
    services = build_services()
    try:
        output = services.draft_generator.run(story_input=story_input, language=language)
        services.logger.append(
            {
                "event": "generate_storyboard_draft",
                "status": "success",
                "run_id": None,
                "provider": output.provider,
                "model": output.model,
                "operation": output.operation,
                "prompt_version": output.prompt_version,
                "provider_calls": output.provider_calls,
                "storyboard_path": str(output.draft_storyboard_path),
                "draft_state_path": str(output.draft_state_path),
                "schema_version": output.schema_version,
            }
        )
        _print_json(output.to_display_dict())
    except (SchemaValidationError, DomainValidationError, ValueError) as exc:
        services.logger.append(
            {
                "event": "generate_storyboard_draft",
                "status": "failure",
                "run_id": None,
                "provider_calls": 0,
                "error": str(exc),
            }
        )
        typer.echo(f"Draft generation failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@app.command("approve-draft")
def approve_draft_command(draft_storyboard_path: Path) -> None:
    services = build_services()
    try:
        output = services.draft_approver.run(draft_storyboard_path)
        services.logger.append(
            {
                "event": "approve_storyboard_draft",
                "status": "success",
                "run_id": None,
                "provider_calls": 0,
                "storyboard_path": str(output.draft_storyboard_path),
                "draft_state_path": str(output.draft_state_path),
                "approved": output.approved,
                "approved_at": output.approved_at,
            }
        )
        _print_json(output.to_display_dict())
    except (SchemaValidationError, DomainValidationError, FileNotFoundError, RuntimeError) as exc:
        services.logger.append(
            {
                "event": "approve_storyboard_draft",
                "status": "failure",
                "run_id": None,
                "provider_calls": 0,
                "storyboard_path": str(draft_storyboard_path),
                "error": str(exc),
            }
        )
        typer.echo(f"Storyboard approval failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@app.command(
    "film",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)
def film_command(
    storyboard_path: Annotated[Path, typer.Argument()] = DEFAULT_STORYBOARD_PATH,
    ctx: typer.Context = ...,  # type: ignore[assignment]
) -> None:
    services = build_services()
    try:
        extra_args = list(ctx.args)
        use_generated_keyframes = False
        use_generated_videos = False
        use_generated_music = False
        for token in extra_args:
            if token == "--with-keyframes":
                use_generated_keyframes = True
            elif token == "--with-videos":
                use_generated_videos = True
            elif token == "--with-music":
                use_generated_music = True
            else:
                raise ValueError(f"Unknown option for film: {token}")
        validation = services.validator.validate_file(storyboard_path)
        output = services.film_runner.run(
            validation.storyboard,
            storyboard_path,
            use_generated_keyframes=use_generated_keyframes,
            use_generated_videos=use_generated_videos,
            use_generated_music=use_generated_music,
        )
        services.logger.append(
            {
                "event": "film",
                "status": "success",
                "storyboard_path": str(storyboard_path),
                "run_id": output.run_id,
                "provider": output.speech_provider,
                "model": (
                    "local-language-router"
                    if services.settings.speech_provider == "local"
                    else "mock-offline"
                ),
                "operation": "phase1a_radio_cut",
                "latency_ms": None,
                "cost_basis": "not-applicable",
                "provider_calls": output.provider_calls,
                "output_artifacts": [
                    str(output.output_video_path),
                    str(output.subtitles_path),
                ],
            }
        )
        _print_json(output.to_display_dict())
    except (SchemaValidationError, DomainValidationError) as exc:
        services.logger.append(
            {
                "event": "film",
                "status": "failure",
                "storyboard_path": str(storyboard_path),
                "run_id": None,
                "provider_calls": 0,
                "error": str(exc),
            }
        )
        typer.echo(f"Film generation failed during validation: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    except Exception as exc:
        services.logger.append(
            {
                "event": "film",
                "status": "failure",
                "storyboard_path": str(storyboard_path),
                "run_id": None,
                "provider_calls": 0,
                "error": str(exc),
            }
        )
        typer.echo(f"Film generation failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@app.command(
    "generate-keyframes",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
    help=(
        "Generate style/character reference sheets and shot keyframes. Supports --stage "
        "(e.g. prepare_reference_sheet), --shot, --character, --style-reference, --force, "
        "and --resume-run-id."
    ),
)
def generate_keyframes_command(
    storyboard_path: Annotated[Path, typer.Argument()] = DEFAULT_STORYBOARD_PATH,
    ctx: typer.Context = ...,  # type: ignore[assignment]
) -> None:
    services = build_services()
    try:
        validation = services.validator.validate_file(storyboard_path)
        parsed = _parse_plan_options(list(ctx.args), storyboard=validation.storyboard)
        output = services.keyframe_generator.run(
            validation.storyboard,
            target_stages=parsed.target_stages if parsed is not None else None,
            target_shots=parsed.target_shots if parsed is not None else None,
            force=parsed.force if parsed is not None else False,
            force_task_ids=parsed.force_task_ids if parsed is not None else (),
            resume_run_id=parsed.resume_run_id if parsed is not None else None,
        )
        _print_json(output.to_display_dict())
        if output.status != "succeeded":
            raise typer.Exit(code=1)
    except typer.Exit:
        raise
    except (SchemaValidationError, DomainValidationError, ValueError, WorkflowStateError) as exc:
        typer.echo(f"Keyframe generation failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    except Exception as exc:
        typer.echo(f"Keyframe generation failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@app.command(
    "generate-videos",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
    help=(
        "Generate deterministic Ken Burns motion video clips from shot keyframes. Supports "
        "--stage, --shot, --character, --style-reference, --force, and --resume-run-id."
    ),
)
def generate_videos_command(
    storyboard_path: Annotated[Path, typer.Argument()] = DEFAULT_STORYBOARD_PATH,
    ctx: typer.Context = ...,  # type: ignore[assignment]
) -> None:
    services = build_services()
    try:
        validation = services.validator.validate_file(storyboard_path)
        parsed = _parse_plan_options(list(ctx.args), storyboard=validation.storyboard)
        output = services.video_runner.run(
            validation.storyboard,
            target_stages=parsed.target_stages if parsed is not None else None,
            target_shots=parsed.target_shots if parsed is not None else None,
            force=parsed.force if parsed is not None else False,
            force_task_ids=parsed.force_task_ids if parsed is not None else (),
            resume_run_id=parsed.resume_run_id if parsed is not None else None,
        )
        _print_json(output.to_display_dict())
        if output.status != "succeeded":
            raise typer.Exit(code=1)
    except typer.Exit:
        raise
    except (SchemaValidationError, DomainValidationError, ValueError, WorkflowStateError) as exc:
        typer.echo(f"Video generation failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    except Exception as exc:
        typer.echo(f"Video generation failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@app.command(
    "generate-music",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
    help=(
        "Generate instrumental music candidates and resolve selection. Supports --stage, "
        "--force, and --resume-run-id."
    ),
)
def generate_music_command(
    storyboard_path: Annotated[Path, typer.Argument()] = DEFAULT_STORYBOARD_PATH,
    ctx: typer.Context = ...,  # type: ignore[assignment]
) -> None:
    services = build_services()
    try:
        validation = services.validator.validate_file(storyboard_path)
        parsed = _parse_plan_options(list(ctx.args), storyboard=validation.storyboard)
        output = services.music_runner.run(
            validation.storyboard,
            target_stages=parsed.target_stages if parsed is not None else None,
            force=parsed.force if parsed is not None else False,
            resume_run_id=parsed.resume_run_id if parsed is not None else None,
        )
        _print_json(output.to_display_dict())
        if output.status != "succeeded":
            raise typer.Exit(code=1)
    except typer.Exit:
        raise
    except (SchemaValidationError, DomainValidationError, ValueError, WorkflowStateError) as exc:
        typer.echo(f"Music generation failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    except Exception as exc:
        typer.echo(f"Music generation failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@app.command("list-music", help="List persisted music candidates and active selection.")
def list_music_command(
    storyboard_path: Annotated[Path, typer.Argument()] = DEFAULT_STORYBOARD_PATH,
) -> None:
    services = build_services()
    try:
        validation = services.validator.validate_file(storyboard_path)
        _print_json(services.music_runner.list_candidates(validation.storyboard))
    except (SchemaValidationError, DomainValidationError, ValueError) as exc:
        typer.echo(f"Listing music candidates failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@app.command(
    "select-music",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
    help="Select a generated music candidate by candidate_id without regenerating audio.",
)
def select_music_command(
    storyboard_path: Path,
    candidate_id: str,
    ctx: typer.Context = ...,  # type: ignore[assignment]
) -> None:
    services = build_services()
    try:
        reason: str | None = None
        args = list(ctx.args)
        idx = 0
        while idx < len(args):
            if args[idx] == "--reason":
                if idx + 1 >= len(args):
                    raise ValueError("Option --reason requires a value.")
                reason = args[idx + 1]
                idx += 2
            else:
                raise ValueError(f"Unknown option for select-music: {args[idx]}")

        validation = services.validator.validate_file(storyboard_path)
        selection = services.music_runner.select_candidate(
            validation.storyboard,
            candidate_id,
            reason=reason,
        )
        _print_json(
            {
                "project_id": selection.project_id,
                "candidate_id": selection.candidate_id,
                "selection_mode": selection.selection_mode,
                "selected_at": selection.selected_at,
                "reason": selection.reason,
            }
        )
    except (SchemaValidationError, DomainValidationError, ValueError) as exc:
        typer.echo(f"Selecting music candidate failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@app.command("assemble")
def assemble_command() -> None:
    typer.echo(
        "Not implemented yet: 'assemble' command is planned for later phases.",
        err=True,
    )
    raise typer.Exit(code=2)


@app.command(
    "export-final",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)
def export_final_command(
    storyboard_path: Annotated[Path, typer.Argument()] = DEFAULT_STORYBOARD_PATH,
    ctx: typer.Context = ...,  # type: ignore[assignment]
) -> None:
    services = build_services()
    try:
        args = list(ctx.args)
        force = False
        resume_run_id: str | None = None
        idx = 0
        while idx < len(args):
            token = args[idx]
            if token == "--force":
                force = True
                idx += 1
            elif token == "--resume-run-id":
                if idx + 1 >= len(args):
                    raise ValueError("--resume-run-id requires a run_id value")
                resume_run_id = args[idx + 1]
                idx += 2
            else:
                raise ValueError(f"Unknown option for assemble: {token}")

        validation = services.validator.validate_file(storyboard_path)
        services.film_runner.run_repository.assert_storyboard_approved_for_film(storyboard_path)
        output = services.export_runner.run(
            validation.storyboard,
            force=force,
            resume_run_id=resume_run_id,
        )
        services.logger.append(
            {
                "event": "assemble_final",
                "status": "success" if output.status == "succeeded" else "failure",
                "run_id": output.run_id,
                "storyboard_path": str(storyboard_path),
                "exports": output.exports,
                "release_manifest_path": output.release_manifest_path,
                "loudness": output.loudness,
            }
        )
        _print_json(output.to_display_dict())
        if output.status != "succeeded":
            raise typer.Exit(code=1)
    except (SchemaValidationError, DomainValidationError, ValueError, RuntimeError) as exc:
        typer.echo(f"Final assembly failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@app.command("smoke-test")
def smoke_test_command() -> None:
    typer.echo(
        "Not implemented yet: 'smoke-test' command is planned for later phases.",
        err=True,
    )
    raise typer.Exit(code=2)


@app.command(
    "benchmark-run",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)
def benchmark_run_command(
    storyboard_path: Annotated[Path, typer.Argument()] = DEFAULT_STORYBOARD_PATH,
    ctx: typer.Context = ...,  # type: ignore[assignment]
) -> None:
    services = build_services()
    try:
        args = list(ctx.args)
        stages: list[str] = []
        shot_id: str | None = None
        seed = 42
        use_cache = True
        idx = 0
        while idx < len(args):
            token = args[idx]
            if token == "--stage":
                if idx + 1 >= len(args):
                    raise ValueError("--stage requires a stage value")
                stages.append(args[idx + 1])
                idx += 2
            elif token == "--shot":
                if idx + 1 >= len(args):
                    raise ValueError("--shot requires a shot_id")
                shot_id = args[idx + 1]
                idx += 2
            elif token == "--seed":
                if idx + 1 >= len(args):
                    raise ValueError("--seed requires an integer")
                seed = int(args[idx + 1])
                idx += 2
            elif token == "--no-cache":
                use_cache = False
                idx += 1
            else:
                raise ValueError(f"Unknown option for benchmark-run: {token}")

        validation = services.validator.validate_file(storyboard_path)
        output = services.benchmark_runner.run(
            validation.storyboard,
            stages=stages or None,  # type: ignore[arg-type]
            shot_id=shot_id,
            seed=seed,
            use_cache=use_cache,
        )
        services.logger.append(
            {
                "event": "benchmark_run",
                "status": "success" if output.failed_count == 0 else "partial",
                "benchmark_id": output.benchmark_id,
                "total_cases": output.total_cases,
                "succeeded_count": output.succeeded_count,
                "failed_count": output.failed_count,
                "cache_hits": output.cache_hits,
            }
        )
        _print_json(output.to_display_dict())
    except (SchemaValidationError, DomainValidationError, ValueError, RuntimeError) as exc:
        typer.echo(f"Benchmark run failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@app.command(
    "benchmark-review",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)
def benchmark_review_command(
    benchmark_id: str,
    ctx: typer.Context = ...,  # type: ignore[assignment]
) -> None:
    services = build_services()
    try:
        args = list(ctx.args)
        reviewer = ""
        scenario = ""
        prefer = ""
        comment = ""
        idx = 0
        while idx < len(args):
            token = args[idx]
            if token == "--reviewer" and idx + 1 < len(args):
                reviewer = args[idx + 1]
                idx += 2
            elif token == "--scenario" and idx + 1 < len(args):
                scenario = args[idx + 1]
                idx += 2
            elif token == "--prefer" and idx + 1 < len(args):
                prefer = args[idx + 1]
                idx += 2
            elif token == "--comment" and idx + 1 < len(args):
                comment = args[idx + 1]
                idx += 2
            else:
                raise ValueError(f"Unknown or incomplete option for benchmark-review: {token}")

        entry = services.benchmark_runner.record_review(
            benchmark_id,
            reviewer_id=reviewer,
            scenario_id=scenario,
            preferred_option=prefer,
            comment=comment,
        )
        _print_json(entry.to_dict())
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(f"Benchmark review failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@app.command(
    "benchmark-report",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)
def benchmark_report_command(
    benchmark_id: str,
    ctx: typer.Context = ...,  # type: ignore[assignment]
) -> None:
    services = build_services()
    try:
        args = list(ctx.args)
        min_reviewers = 5
        idx = 0
        while idx < len(args):
            token = args[idx]
            if token == "--min-reviewers" and idx + 1 < len(args):
                min_reviewers = int(args[idx + 1])
                idx += 2
            else:
                raise ValueError(f"Unknown or incomplete option for benchmark-report: {token}")

        json_path, md_path, payload = services.benchmark_runner.build_report(
            benchmark_id,
            min_reviewers=min_reviewers,
        )
        _print_json(
            {
                "benchmark_id": payload["benchmark_id"],
                "report_json_path": str(json_path),
                "report_md_path": str(md_path),
                "reviewer_summary": payload["reviewer_summary"],
            }
        )
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(f"Benchmark report failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@app.command("mcp")
def mcp_command() -> None:
    """Start the optional local MCP server over stdio transport."""
    from heritage_short.interfaces.mcp.server import run_stdio_server

    try:
        run_stdio_server()
    except RuntimeError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=2) from exc


@app.command(
    "web",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)
def web_command(ctx: typer.Context) -> None:
    """Start the optional local family-facing web studio."""
    from heritage_short.interfaces.web.app import run_web_server

    host = "127.0.0.1"
    port = 8000
    args = list(ctx.args)
    idx = 0
    try:
        while idx < len(args):
            token = args[idx]
            if token == "--host" and idx + 1 < len(args):
                host = args[idx + 1]
                idx += 2
            elif token == "--port" and idx + 1 < len(args):
                port = int(args[idx + 1])
                if port < 1 or port > 65535:
                    raise ValueError("--port must be between 1 and 65535.")
                idx += 2
            else:
                raise ValueError(f"Unknown or incomplete option for web: {token}")
        run_web_server(host=host, port=port)
    except ValueError as exc:
        typer.echo(f"Invalid web option: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    except RuntimeError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=2) from exc


def main() -> None:
    app()


if __name__ == "__main__":
    main()
