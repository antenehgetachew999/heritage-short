from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from heritage_short.bootstrap.wiring import build_services
from heritage_short.domain.errors import DomainValidationError, SchemaValidationError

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


@app.command("plan")
def plan_command(storyboard_path: Path) -> None:
    services = build_services()
    try:
        result = services.validator.validate_file(storyboard_path)
        plan = services.planner.build(result.storyboard, storyboard_path)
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
    except (SchemaValidationError, DomainValidationError) as exc:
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


@app.command("film")
def film_command(
    storyboard_path: Annotated[Path, typer.Argument()] = DEFAULT_STORYBOARD_PATH,
) -> None:
    services = build_services()
    try:
        validation = services.validator.validate_file(storyboard_path)
        output = services.film_runner.run(validation.storyboard, storyboard_path)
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


@app.command("assemble")
def assemble_command() -> None:
    typer.echo(
        "Not implemented yet: 'assemble' command is planned for later phases.",
        err=True,
    )
    raise typer.Exit(code=2)


@app.command("smoke-test")
def smoke_test_command() -> None:
    typer.echo(
        "Not implemented yet: 'smoke-test' command is planned for later phases.",
        err=True,
    )
    raise typer.Exit(code=2)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
