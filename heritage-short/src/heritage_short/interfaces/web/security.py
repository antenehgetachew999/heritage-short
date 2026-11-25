from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

_AUTH_HEADER_RE = re.compile(r"(Authorization:\s*Key\s+)[^\s\"']+", re.IGNORECASE)
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,80}$")


class WebSecurityError(ValueError):
    """Raised when a web request violates workspace confinement or CSRF/input rules."""


def resolve_confined_path(raw_path: str, root_dir: Path) -> Path:
    cleaned = raw_path.strip()
    if not cleaned:
        raise WebSecurityError("Path must not be empty.")
    if "\x00" in cleaned:
        raise WebSecurityError("Path contains invalid null byte.")
    root_resolved = root_dir.resolve()
    candidate = Path(cleaned)
    resolved = (
        candidate.resolve()
        if candidate.is_absolute()
        else (root_resolved / candidate).resolve()
    )
    if not resolved.is_relative_to(root_resolved):
        raise WebSecurityError("Access denied: path escapes permitted workspace directory.")
    return resolved


def sanitize_identifier(raw_id: str, *, label: str = "identifier") -> str:
    cleaned = raw_id.strip()
    if not cleaned or not _RUN_ID_RE.fullmatch(cleaned):
        raise WebSecurityError(f"Invalid {label} format.")
    return cleaned


def collect_runtime_secrets(extra_secrets: tuple[str | None, ...] = ()) -> tuple[str, ...]:
    candidates = [
        *extra_secrets,
        os.environ.get("FAL_KEY"),
        os.environ.get("HERITAGE_SHORT_VIDEO_API_KEY"),
        os.environ.get("HERITAGE_SHORT_MUSIC_API_KEY"),
    ]
    return tuple(c.strip() for c in candidates if isinstance(c, str) and c.strip())


def redact_sensitive_text(
    text: str,
    *,
    secrets: tuple[str, ...] = (),
    workspace_root: Path | None = None,
) -> str:
    redacted = _AUTH_HEADER_RE.sub(r"\1[REDACTED]", text)
    for secret in secrets:
        redacted = redacted.replace(secret, "[REDACTED]")
    if workspace_root is not None:
        root_str = str(workspace_root.resolve())
        redacted = redacted.replace(root_str + "/", "").replace(root_str, "<workspace>")
    return redacted


def sanitize_json_payload(
    value: Any,
    *,
    secrets: tuple[str, ...] = (),
    workspace_root: Path | None = None,
) -> Any:
    if isinstance(value, str):
        return redact_sensitive_text(value, secrets=secrets, workspace_root=workspace_root)
    if isinstance(value, Path):
        resolved = value.resolve()
        if workspace_root is not None and resolved.is_relative_to(workspace_root.resolve()):
            return resolved.relative_to(workspace_root.resolve()).as_posix()
        return resolved.name
    if isinstance(value, dict):
        return {
            str(k): sanitize_json_payload(v, secrets=secrets, workspace_root=workspace_root)
            for k, v in value.items()
        }
    if isinstance(value, list | tuple):
        return [
            sanitize_json_payload(item, secrets=secrets, workspace_root=workspace_root)
            for item in value
        ]
    return value
