from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from heritage_short.application.validate_storyboard import SchemaValidationError
from heritage_short.bootstrap.wiring import Services, build_services
from heritage_short.domain.errors import DomainValidationError

_AUTH_HEADER_RE = re.compile(r"(Authorization:\s*Key\s+)[^\s\"']+", re.IGNORECASE)


class WorkspacePathError(ValueError):
    """Raised when a user-supplied path escapes the permitted workspace root."""


def resolve_workspace_path(raw_path: str, workspace_root: Path) -> Path:
    cleaned = raw_path.strip()
    if not cleaned:
        raise WorkspacePathError("Path must not be empty.")
    if "\x00" in cleaned:
        raise WorkspacePathError("Path contains invalid null byte.")
    root_resolved = workspace_root.resolve()
    candidate = Path(cleaned)
    resolved = (
        candidate.resolve()
        if candidate.is_absolute()
        else (root_resolved / candidate).resolve()
    )
    if not resolved.is_relative_to(root_resolved):
        raise WorkspacePathError(
            f"Access denied: path '{raw_path}' is outside the project workspace."
        )
    return resolved


def _sanitize_run_id(run_id: str) -> str:
    cleaned = run_id.strip()
    if not cleaned or not re.fullmatch(r"[A-Za-z0-9_-]{3,80}", cleaned):
        raise ValueError("Invalid run_id format.")
    return cleaned


MCP_TOOL_SCHEMAS: tuple[dict[str, Any], ...] = (
    {
        "name": "validate_storyboard",
        "description": "Validate a storyboard JSON file against schema and domain invariants.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "storyboard_path": {
                    "type": "string",
                    "description": "Workspace-relative path to the storyboard JSON file.",
                }
            },
            "required": ["storyboard_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "plan_film",
        "description": "Build a deterministic workflow execution plan and cache dry-run report.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "storyboard_path": {
                    "type": "string",
                    "description": "Workspace-relative path to the storyboard JSON file.",
                }
            },
            "required": ["storyboard_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "generate_shot",
        "description": "Generate keyframe or motion-video artifacts for a single storyboard shot.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "storyboard_path": {
                    "type": "string",
                    "description": "Workspace-relative path to the storyboard JSON file.",
                },
                "shot_id": {
                    "type": "string",
                    "description": "Target shot_id from the storyboard.",
                },
                "stage": {
                    "type": "string",
                    "enum": ["generate_keyframe", "generate_motion_video"],
                    "default": "generate_keyframe",
                    "description": "Target shot generation stage.",
                },
                "force": {
                    "type": "boolean",
                    "default": False,
                    "description": "Bypass cache and regenerate the target shot.",
                },
            },
            "required": ["storyboard_path", "shot_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "run_film",
        "description": "Run the film assembly pipeline for an approved storyboard.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "storyboard_path": {
                    "type": "string",
                    "description": "Workspace-relative path to the storyboard JSON file.",
                },
                "use_generated_keyframes": {"type": "boolean", "default": False},
                "use_generated_videos": {"type": "boolean", "default": False},
                "use_generated_music": {"type": "boolean", "default": False},
                "final_export": {
                    "type": "boolean",
                    "default": False,
                    "description": "Run Phase 3 dual-aspect mastering and release export.",
                },
            },
            "required": ["storyboard_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_run_status",
        "description": "Retrieve status, task counts, and artifact references for a workflow run.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {
                    "type": "string",
                    "description": "Workflow or film run_id.",
                }
            },
            "required": ["run_id"],
            "additionalProperties": False,
        },
    },
)


class HeritageShortMcpToolkit:
    """Thin, workspace-confined MCP adapter over existing Heritage Short use cases."""

    def __init__(
        self,
        workspace_root: Path | None = None,
        services: Services | None = None,
    ) -> None:
        self.workspace_root = (workspace_root or Path.cwd()).resolve()
        self._services = services

    def _get_services(self) -> Services:
        if self._services is None:
            self._services = build_services(self.workspace_root)
        return self._services

    def _collect_secrets(self) -> tuple[str, ...]:
        secrets: list[str] = []
        services = self._get_services()
        for candidate in (
            services.settings.video_api_key,
            services.settings.music_api_key,
            os.environ.get("FAL_KEY"),
            os.environ.get("HERITAGE_SHORT_VIDEO_API_KEY"),
            os.environ.get("HERITAGE_SHORT_MUSIC_API_KEY"),
        ):
            if candidate and candidate.strip():
                secrets.append(candidate.strip())
        return tuple(secrets)

    def _redact(self, text: str) -> str:
        redacted = _AUTH_HEADER_RE.sub(r"\1[REDACTED]", text)
        for secret in self._collect_secrets():
            redacted = redacted.replace(secret, "[REDACTED]")
        return redacted

    def _relativize(self, path: Path) -> str:
        resolved = path.resolve()
        if resolved.is_relative_to(self.workspace_root):
            return resolved.relative_to(self.workspace_root).as_posix()
        return resolved.name

    def _sanitize_payload(self, value: Any) -> Any:
        if isinstance(value, str):
            return self._redact(value)
        if isinstance(value, Path):
            return self._relativize(value)
        if isinstance(value, dict):
            return {str(k): self._sanitize_payload(v) for k, v in value.items()}
        if isinstance(value, list | tuple):
            return [self._sanitize_payload(item) for item in value]
        return value

    def _require_str(self, arguments: dict[str, Any], key: str) -> str:
        val = arguments.get(key)
        if not isinstance(val, str) or not val.strip():
            raise ValueError(f"Parameter '{key}' must be a non-empty string.")
        return val.strip()

    def _optional_bool(self, arguments: dict[str, Any], key: str, default: bool = False) -> bool:
        if key not in arguments:
            return default
        val = arguments[key]
        if not isinstance(val, bool):
            raise ValueError(f"Parameter '{key}' must be a boolean.")
        return val

    def validate_storyboard(self, arguments: dict[str, Any]) -> dict[str, Any]:
        raw_path = self._require_str(arguments, "storyboard_path")
        sb_path = resolve_workspace_path(raw_path, self.workspace_root)
        result = self._get_services().validator.validate_file(sb_path)
        sha256 = hashlib.sha256(sb_path.read_bytes()).hexdigest()
        return {
            "status": "valid",
            "storyboard_path": self._relativize(sb_path),
            "project_id": result.storyboard.project.project_id,
            "shot_count": len(result.storyboard.shots),
            "sha256": sha256,
        }

    def plan_film(self, arguments: dict[str, Any]) -> dict[str, Any]:
        raw_path = self._require_str(arguments, "storyboard_path")
        sb_path = resolve_workspace_path(raw_path, self.workspace_root)
        services = self._get_services()
        validation = services.validator.validate_file(sb_path)
        plan = services.planner.build(validation.storyboard, sb_path)
        return self._sanitize_payload(plan.to_display_dict())  # type: ignore[no-any-return]

    def generate_shot(self, arguments: dict[str, Any]) -> dict[str, Any]:
        raw_path = self._require_str(arguments, "storyboard_path")
        shot_id = self._require_str(arguments, "shot_id")
        stage = str(arguments.get("stage") or "generate_keyframe")
        if stage not in {"generate_keyframe", "generate_motion_video"}:
            raise ValueError(
                "Parameter 'stage' must be 'generate_keyframe' or 'generate_motion_video'."
            )
        force = self._optional_bool(arguments, "force", default=False)

        sb_path = resolve_workspace_path(raw_path, self.workspace_root)
        services = self._get_services()
        validation = services.validator.validate_file(sb_path)
        if not any(s.shot_id == shot_id for s in validation.storyboard.shots):
            raise ValueError(f"Unknown shot_id '{shot_id}' in storyboard.")

        if stage == "generate_motion_video":
            vid_out = services.video_runner.run(
                validation.storyboard,
                target_shots=(shot_id,),
                force=force,
            )
            return self._sanitize_payload(vid_out.to_display_dict())  # type: ignore[no-any-return]

        kf_out = services.keyframe_generator.run(
            validation.storyboard,
            target_shots=(shot_id,),
            force=force,
        )
        return self._sanitize_payload(kf_out.to_display_dict())  # type: ignore[no-any-return]

    def run_film(self, arguments: dict[str, Any]) -> dict[str, Any]:
        raw_path = self._require_str(arguments, "storyboard_path")
        use_keyframes = self._optional_bool(arguments, "use_generated_keyframes", False)
        use_videos = self._optional_bool(arguments, "use_generated_videos", False)
        use_music = self._optional_bool(arguments, "use_generated_music", False)
        final_export = self._optional_bool(arguments, "final_export", False)

        sb_path = resolve_workspace_path(raw_path, self.workspace_root)
        services = self._get_services()
        validation = services.validator.validate_file(sb_path)

        if final_export:
            services.film_runner.run_repository.assert_storyboard_approved_for_film(sb_path)
            export_out = services.export_runner.run(validation.storyboard)
            return self._sanitize_payload(export_out.to_display_dict())  # type: ignore[no-any-return]

        film_out = services.film_runner.run(
            validation.storyboard,
            sb_path,
            use_generated_keyframes=use_keyframes,
            use_generated_videos=use_videos,
            use_generated_music=use_music,
        )
        return self._sanitize_payload(film_out.to_display_dict())  # type: ignore[no-any-return]

    def get_run_status(self, arguments: dict[str, Any]) -> dict[str, Any]:
        run_id = _sanitize_run_id(self._require_str(arguments, "run_id"))
        services = self._get_services()
        runtime_dir = services.settings.resolve_path(
            services.settings.runtime_dir,
            self.workspace_root,
        )
        run_dir = (runtime_dir / "runs" / run_id).resolve()
        if not run_dir.is_relative_to(runtime_dir.resolve()):
            raise WorkspacePathError("Run directory escapes configured runtime_dir.")

        workflow_state_path = run_dir / "workflow_state.json"
        run_summary_path = run_dir / "run_summary.json"
        manifest_path = run_dir / "manifest.json"

        if workflow_state_path.exists():
            state = json.loads(workflow_state_path.read_text(encoding="utf-8"))
            tasks = state.get("tasks", {})
            counts: dict[str, int] = {}
            for rec in tasks.values():
                st = str(rec.get("status", "unknown"))
                counts[st] = counts.get(st, 0) + 1
            return self._sanitize_payload(  # type: ignore[no-any-return]
                {
                    "run_id": run_id,
                    "status": state.get("status", "unknown"),
                    "project_id": state.get("project_id"),
                    "task_counts": counts,
                    "updated_at": state.get("updated_at"),
                }
            )
        if run_summary_path.exists():
            summary = json.loads(run_summary_path.read_text(encoding="utf-8"))
            return self._sanitize_payload(  # type: ignore[no-any-return]
                {
                    "run_id": run_id,
                    "status": summary.get("status", "unknown"),
                    "summary": summary,
                }
            )
        if manifest_path.exists():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            return self._sanitize_payload(  # type: ignore[no-any-return]
                {
                    "run_id": run_id,
                    "status": "recorded",
                    "mode": manifest.get("mode"),
                    "created_at": manifest.get("created_at"),
                }
            )
        raise FileNotFoundError(f"Run '{run_id}' was not found in runtime directory.")

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        args = arguments if isinstance(arguments, dict) else {}
        try:
            if name == "validate_storyboard":
                return self.validate_storyboard(args)
            if name == "plan_film":
                return self.plan_film(args)
            if name == "generate_shot":
                return self.generate_shot(args)
            if name == "run_film":
                return self.run_film(args)
            if name == "get_run_status":
                return self.get_run_status(args)
            return {
                "status": "error",
                "error_type": "unknown_tool",
                "message": f"Unknown MCP tool '{name}'.",
            }
        except (
            WorkspacePathError,
            SchemaValidationError,
            DomainValidationError,
            ValueError,
        ) as exc:
            return {
                "status": "error",
                "error_type": "validation_error",
                "message": self._redact(str(exc)),
            }
        except FileNotFoundError as exc:
            return {
                "status": "error",
                "error_type": "not_found",
                "message": self._redact(str(exc)),
            }
        except Exception as exc:
            return {
                "status": "error",
                "error_type": "execution_error",
                "message": self._redact(str(exc)),
            }

    async def call_tool_async(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await asyncio.to_thread(self.call_tool, name, arguments)


def create_mcp_server(workspace_root: Path | None = None) -> tuple[Any, HeritageShortMcpToolkit]:
    """Construct an MCP low-level Server if the optional 'mcp' SDK is installed."""
    try:
        from mcp import types
        from mcp.server.lowlevel import Server
    except ImportError as exc:
        raise RuntimeError(
            "Optional 'mcp' package is not installed. "
            "Install it with: pip install -e '.[mcp]'"
        ) from exc

    toolkit = HeritageShortMcpToolkit(workspace_root=workspace_root)
    server = Server("heritage-short")

    @server.list_tools()  # type: ignore[untyped-decorator,no-untyped-call]
    async def _list_tools() -> list[Any]:
        return [
            types.Tool(
                name=schema["name"],
                description=schema["description"],
                inputSchema=schema["inputSchema"],
            )
            for schema in MCP_TOOL_SCHEMAS
        ]

    @server.call_tool()  # type: ignore[untyped-decorator]
    async def _call_tool(name: str, arguments: dict[str, Any] | None) -> list[Any]:
        result = await toolkit.call_tool_async(name, arguments)
        return [types.TextContent(type="text", text=json.dumps(result, indent=2, sort_keys=True))]

    return server, toolkit


async def _run_stdio_async(workspace_root: Path | None = None) -> None:
    try:
        from mcp.server.stdio import stdio_server
    except ImportError as exc:
        raise RuntimeError(
            "Optional 'mcp' package is not installed. "
            "Install it with: pip install -e '.[mcp]'"
        ) from exc

    server, _toolkit = create_mcp_server(workspace_root=workspace_root)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options(),
        )


def run_stdio_server(workspace_root: Path | None = None) -> None:
    asyncio.run(_run_stdio_async(workspace_root=workspace_root))


if __name__ == "__main__":
    run_stdio_server()
