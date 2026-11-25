from __future__ import annotations

import asyncio
import json
import shutil
import sys
import types as py_types
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from heritage_short.interfaces.cli.app import app
from heritage_short.interfaces.mcp.server import (
    MCP_TOOL_SCHEMAS,
    HeritageShortMcpToolkit,
    WorkspacePathError,
    create_mcp_server,
    resolve_workspace_path,
)


def _setup_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    shutil.copytree("schema", tmp_path / "schema")
    sb_src = Path("tests/fixtures/storyboard_valid.json")
    raw = json.loads(sb_src.read_text(encoding="utf-8"))
    raw["shots"][0]["intended_duration_sec"] = 1.5
    raw["shots"][1]["intended_duration_sec"] = 1.5
    raw["music"]["target_duration_sec"] = 3.0
    raw["outputs"]["formats"] = [
        {"name": "vertical", "aspect_ratio": "9:16", "resolution": "360x640"},
        {"name": "horizontal", "aspect_ratio": "16:9", "resolution": "640x360"},
    ]
    sb_dest = tmp_path / "storyboards" / "story.json"
    sb_dest.parent.mkdir(parents=True, exist_ok=True)
    sb_dest.write_text(json.dumps(raw), encoding="utf-8")

    monkeypatch.setenv("HERITAGE_SHORT_RUNTIME_DIR", str(tmp_path / "pipeline-data"))
    monkeypatch.setenv("HERITAGE_SHORT_RUNS_JSONL", str(tmp_path / "runs.jsonl"))
    monkeypatch.setenv("HERITAGE_SHORT_IMAGE_WIDTH", "128")
    monkeypatch.setenv("HERITAGE_SHORT_IMAGE_HEIGHT", "128")
    monkeypatch.setenv("HERITAGE_SHORT_EXPORT_END_CARD_DURATION_SEC", "1.0")
    return tmp_path


def test_mcp_tool_schemas_match_specification() -> None:
    names = [s["name"] for s in MCP_TOOL_SCHEMAS]
    assert names == [
        "validate_storyboard",
        "plan_film",
        "generate_shot",
        "run_film",
        "get_run_status",
    ]
    for schema in MCP_TOOL_SCHEMAS:
        assert schema["inputSchema"]["additionalProperties"] is False


def test_mcp_workspace_path_confinement_and_secret_redaction(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)
    outside = tmp_path.parent / "outside_secret.json"
    outside.write_text("{}", encoding="utf-8")

    with pytest.raises(WorkspacePathError):
        resolve_workspace_path("../outside_secret.json", ws)
    with pytest.raises(WorkspacePathError):
        resolve_workspace_path(str(outside), ws)
    with pytest.raises(WorkspacePathError):
        resolve_workspace_path("story\x00.json", ws)

    monkeypatch.setenv("FAL_KEY", "super_secret_fal_key_123")
    toolkit = HeritageShortMcpToolkit(workspace_root=ws)

    # Path traversal via call_tool returns safe structured error
    trav_res = toolkit.call_tool("validate_storyboard", {"storyboard_path": "../outside.json"})
    assert trav_res["status"] == "error"
    assert trav_res["error_type"] == "validation_error"

    # Secret redaction in error handling
    assert "super_secret_fal_key_123" not in toolkit._redact(
        "Authorization: Key super_secret_fal_key_123 failed"
    )


def test_mcp_toolkit_executes_all_five_tools_offline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)
    toolkit = HeritageShortMcpToolkit(workspace_root=ws)

    val = toolkit.call_tool("validate_storyboard", {"storyboard_path": "storyboards/story.json"})
    assert val["status"] == "valid"
    assert val["project_id"] == "fixture_001"
    assert val["shot_count"] == 2

    plan = toolkit.call_tool("plan_film", {"storyboard_path": "storyboards/story.json"})
    assert plan["mode"] == "plan"
    assert plan["task_count"] >= 5

    shot_kf = toolkit.call_tool(
        "generate_shot",
        {
            "storyboard_path": "storyboards/story.json",
            "shot_id": "shot_001",
            "stage": "generate_keyframe",
        },
    )
    assert shot_kf["status"] == "succeeded"
    assert "shot_001" in shot_kf["generated_images"]

    # Invalid shot_id and unknown tool return safe errors
    bad_shot = toolkit.call_tool(
        "generate_shot",
        {"storyboard_path": "storyboards/story.json", "shot_id": "missing_shot"},
    )
    assert bad_shot["status"] == "error"
    assert bad_shot["error_type"] == "validation_error"

    unknown = toolkit.call_tool("nonexistent_tool", {})
    assert unknown["status"] == "error"
    assert unknown["error_type"] == "unknown_tool"

    # Run film (radio cut) and check get_run_status
    film_res = toolkit.call_tool("run_film", {"storyboard_path": "storyboards/story.json"})
    assert "run_id" in film_res
    status_res = toolkit.call_tool("get_run_status", {"run_id": film_res["run_id"]})
    assert status_res["run_id"] == film_res["run_id"]
    assert status_res["status"] in {"recorded", "succeeded", "completed"}

    # Missing or traversal run_id returns safe error
    bad_run = toolkit.call_tool("get_run_status", {"run_id": "../escape"})
    assert bad_run["status"] == "error"


def test_mcp_optional_dependency_isolation_and_mocked_sdk_startup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)

    # Core CLI works without mcp installed, and `heritage-short mcp` exits cleanly with code 2
    cli = CliRunner()
    res_val = cli.invoke(app, ["validate", str(ws / "storyboards" / "story.json")])
    assert res_val.exit_code == 0

    # Simulate mcp not installed to verify guarded startup and CLI isolation
    for mod in ("mcp", "mcp.types", "mcp.server", "mcp.server.lowlevel", "mcp.server.stdio"):
        monkeypatch.setitem(sys.modules, mod, None)  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="Optional 'mcp' package is not installed"):
        create_mcp_server(ws)
    res_mcp = cli.invoke(app, ["mcp"])
    assert res_mcp.exit_code == 2
    assert "pip install -e '.[mcp]'" in res_mcp.output

    # Verify create_mcp_server with a mocked official mcp SDK module
    fake_mcp = py_types.ModuleType("mcp")
    fake_types = py_types.ModuleType("mcp.types")
    fake_server_pkg = py_types.ModuleType("mcp.server")
    fake_lowlevel = py_types.ModuleType("mcp.server.lowlevel")

    class _Tool:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs

    class _TextContent:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs

    class _FakeServer:
        def __init__(self, name: str) -> None:
            self.name = name
            self.list_fn: Any = None
            self.call_fn: Any = None

        def list_tools(self) -> Any:
            def _dec(fn: Any) -> Any:
                self.list_fn = fn
                return fn

            return _dec

        def call_tool(self) -> Any:
            def _dec(fn: Any) -> Any:
                self.call_fn = fn
                return fn

            return _dec

    fake_types.Tool = _Tool  # type: ignore[attr-defined]
    fake_types.TextContent = _TextContent  # type: ignore[attr-defined]
    fake_lowlevel.Server = _FakeServer  # type: ignore[attr-defined]
    fake_mcp.types = fake_types  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "mcp", fake_mcp)
    monkeypatch.setitem(sys.modules, "mcp.types", fake_types)
    monkeypatch.setitem(sys.modules, "mcp.server", fake_server_pkg)
    monkeypatch.setitem(sys.modules, "mcp.server.lowlevel", fake_lowlevel)

    server, _toolkit = create_mcp_server(ws)
    tools = asyncio.run(server.list_fn())
    assert len(tools) == 5
    call_out = asyncio.run(
        server.call_fn("validate_storyboard", {"storyboard_path": "storyboards/story.json"})
    )
    parsed = json.loads(call_out[0].kwargs["text"])
    assert parsed["status"] == "valid"


def test_mcp_and_cli_export_final_enforce_draft_approval_gate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)
    monkeypatch.chdir(ws)

    toolkit = HeritageShortMcpToolkit(workspace_root=ws)
    services = toolkit._get_services()
    draft_out = services.draft_generator.run("Grandmother sang by the hearth at dusk.")
    draft_rel = draft_out.draft_storyboard_path.resolve().relative_to(ws.resolve()).as_posix()

    # MCP run_film(..., final_export=True) must block unapproved drafts
    mcp_res = toolkit.call_tool(
        "run_film",
        {"storyboard_path": draft_rel, "final_export": True},
    )
    assert mcp_res["status"] == "error"
    assert "not approved" in mcp_res["message"]

    # CLI export-final must also block unapproved drafts
    cli = CliRunner()
    cli_res = cli.invoke(app, ["export-final", draft_rel])
    assert cli_res.exit_code == 1
    assert "not approved" in cli_res.output


def test_mcp_real_sdk_stdio_handshake_discovery_and_confinement(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("mcp")
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    ws = _setup_workspace(tmp_path, monkeypatch)
    outside = tmp_path.parent / "outside_mcp_secret.json"
    outside.write_text('{"secret": true}', encoding="utf-8")
    symlink_escape = ws / "storyboards" / "escape.json"
    symlink_escape.symlink_to(outside)

    async def _run_client() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "heritage_short.interfaces.mcp.server"],
            cwd=str(ws),
            env={
                "PATH": str(Path(sys.executable).parent) + ":" + "/usr/bin:/bin",
                "HERITAGE_SHORT_RUNTIME_DIR": str(ws / "pipeline-data"),
                "HERITAGE_SHORT_RUNS_JSONL": str(ws / "runs.jsonl"),
                "FAL_KEY": "fal-stdio-secret",
            },
        )
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                init_res = await session.initialize()
                assert init_res.serverInfo.name == "heritage-short"

                tools_res = await session.list_tools()
                names = [t.name for t in tools_res.tools]
                assert names == [
                    "validate_storyboard",
                    "plan_film",
                    "generate_shot",
                    "run_film",
                    "get_run_status",
                ]

                val_res = await session.call_tool(
                    "validate_storyboard",
                    {"storyboard_path": "storyboards/story.json"},
                )
                val_payload = json.loads(val_res.content[0].text)  # type: ignore[union-attr]
                assert val_payload["status"] == "valid"

                plan_res = await session.call_tool(
                    "plan_film",
                    {"storyboard_path": "storyboards/story.json"},
                )
                plan_payload = json.loads(plan_res.content[0].text)  # type: ignore[union-attr]
                assert plan_payload["task_count"] > 0

                esc_res = await session.call_tool(
                    "validate_storyboard",
                    {"storyboard_path": "storyboards/escape.json"},
                )
                esc_payload = json.loads(esc_res.content[0].text)  # type: ignore[union-attr]
                assert esc_payload["status"] == "error"
                assert esc_payload["error_type"] == "validation_error"
                assert "outside the project workspace" in esc_payload["message"]

                unk_res = await session.call_tool("nonexistent_tool", {})
                unk_payload = json.loads(unk_res.content[0].text)  # type: ignore[union-attr]
                assert unk_payload["status"] == "error"
                assert unk_payload["error_type"] == "unknown_tool"

    try:
        asyncio.run(_run_client())
    finally:
        if outside.exists():
            outside.unlink()
