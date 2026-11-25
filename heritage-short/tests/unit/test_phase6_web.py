from __future__ import annotations

import json
import re
import shutil
import socket
import sys
import threading
import time
import types as py_types
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from heritage_short.interfaces.cli.app import app
from heritage_short.interfaces.web.app import create_web_app
from heritage_short.interfaces.web.controller import (
    MAX_ACTIVE_JOBS,
    MAX_RETAINED_JOBS,
    MAX_STORY_PROMPT_CHARS,
    MAX_STORYBOARD_BYTES,
    HeritageShortWebController,
)
from heritage_short.interfaces.web.security import WebSecurityError, redact_sensitive_text
from heritage_short.interfaces.web.templates import render_studio_html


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


def test_web_controller_full_offline_family_workflow(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)
    controller = HeritageShortWebController(workspace_root=ws)
    try:
        # 1. Create a draft from a story prompt
        draft_out = controller.create_draft(
            "Grandmother baked warm bread in Addis Ababa as the morning rain fell."
        )
        draft_path = draft_out["draft_storyboard_path"]
        assert draft_path.endswith("storyboard.json")

        # 2. List storyboards shows both curated and unapproved draft
        listed = controller.list_storyboards()["storyboards"]
        by_path = {item["path"]: item for item in listed}
        assert "storyboards/story.json" in by_path
        assert by_path["storyboards/story.json"]["approved"] is True
        assert draft_path in by_path
        assert by_path[draft_path]["is_draft"] is True
        assert by_path[draft_path]["approved"] is False

        # 3. Preview, validate, and save edit on the draft
        detail = controller.get_storyboard_detail(draft_path)
        assert detail["approved"] is False
        edited = dict(detail["storyboard"])
        edited["project"]["title"] = "Morning Bread in Addis Ababa"
        saved = controller.save_storyboard(draft_path, edited)
        assert saved["saved"] is True

        validated = controller.validate_storyboard(draft_path)
        assert validated["valid"] is True
        assert validated["title"] == "Morning Bread in Addis Ababa"

        # 4. Human approval gate blocks unapproved draft run
        with pytest.raises(RuntimeError, match="not approved"):
            controller.start_run(draft_path)

        # 5. Approve draft
        approval = controller.approve_draft(draft_path)
        assert approval["approved"] is True
        detail_after = controller.get_storyboard_detail(draft_path)
        assert detail_after["approved"] is True

        # 6. Pre-run plan & resource estimate
        plan = controller.plan_and_estimate("storyboards/story.json")
        assert plan["resource_estimate"]["is_estimate"] is True
        assert plan["resource_estimate"]["estimated_cost_usd"] == 0.0
        assert plan["resource_estimate"]["providers"]["speech"] == "mock"

        # 7. Launch async run on approved storyboard and poll to completion
        job_info = controller.start_run("storyboards/story.json")
        job_id = job_info["job_id"]
        deadline = time.monotonic() + 30.0
        job_state: dict[str, Any] = {}
        while time.monotonic() < deadline:
            job_state = controller.get_job(job_id)
            if job_state["status"] in {"succeeded", "failed"}:
                break
            time.sleep(0.05)

        assert job_state["status"] == "succeeded", job_state
        result = job_state["result"]
        assert result is not None
        assert result["output_video_path"].endswith(".mp4")

        # 8. Confined artifact preview & run status lookup
        artifact = controller.resolve_artifact_for_preview(result["output_video_path"])
        assert artifact.is_file()
        run_status = controller.get_run_status(result["run_id"])
        assert run_status["run_id"] == result["run_id"]
    finally:
        controller.shutdown()


def test_web_security_confinement_csrf_limits_and_redaction(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)
    monkeypatch.setenv("FAL_KEY", "fal-super-secret-value")
    outside_file = tmp_path.parent / "outside_secret.json"
    outside_file.write_text('{"secret": true}', encoding="utf-8")

    symlink_escape = ws / "storyboards" / "escape.json"
    symlink_escape.symlink_to(outside_file)

    controller = HeritageShortWebController(workspace_root=ws)
    try:
        # CSRF verification
        controller.verify_csrf(controller.csrf_token)
        with pytest.raises(WebSecurityError, match="CSRF"):
            controller.verify_csrf(None)
        with pytest.raises(WebSecurityError, match="CSRF"):
            controller.verify_csrf("wrong-token")

        # Path traversal, null bytes, and symlink escape
        with pytest.raises(WebSecurityError):
            controller.get_storyboard_detail("../outside_secret.json")
        with pytest.raises(WebSecurityError):
            controller.get_storyboard_detail("storyboards/story\x00.json")
        with pytest.raises(WebSecurityError):
            controller.get_storyboard_detail("storyboards/escape.json")

        # Save confinement: cannot write outside storyboards/ or drafts/
        detail = controller.get_storyboard_detail("storyboards/story.json")
        with pytest.raises(WebSecurityError):
            controller.save_storyboard("schema/evil.json", detail["storyboard"])

        # Artifact confinement & extension allowlist
        with pytest.raises(WebSecurityError):
            controller.resolve_artifact_for_preview("storyboards/story.json")
        bad_ext = ws / "pipeline-data" / "secret.env"
        bad_ext.parent.mkdir(parents=True, exist_ok=True)
        bad_ext.write_text("FAL_KEY=abc", encoding="utf-8")
        with pytest.raises(WebSecurityError, match="Unsupported artifact"):
            controller.resolve_artifact_for_preview("secret.env")

        # Input size limits
        with pytest.raises(WebSecurityError, match="maximum length"):
            controller.create_draft("x" * (MAX_STORY_PROMPT_CHARS + 1))

        oversized = dict(detail["storyboard"])
        oversized["extra_pad"] = "a" * MAX_STORYBOARD_BYTES
        with pytest.raises(WebSecurityError, match="maximum allowed size"):
            controller.save_storyboard("storyboards/story.json", oversized)

        # Secret and host-path redaction
        raw_err = (
            f"Authorization: Key fal-super-secret-value failed at "
            f"{ws}/storyboards/story.json"
        )
        redacted = redact_sensitive_text(
            raw_err,
            secrets=("fal-super-secret-value",),
            workspace_root=ws,
        )
        assert "fal-super-secret-value" not in redacted
        assert str(ws.resolve()) not in redacted
        assert "storyboards/story.json" in redacted
    finally:
        controller.shutdown()
        if outside_file.exists():
            outside_file.unlink()


def test_web_controller_serializes_concurrent_runs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)
    controller = HeritageShortWebController(workspace_root=ws)
    active = 0
    max_active = 0
    guard = threading.Lock()

    services = controller.get_services()
    orig_run = services.film_runner.run

    def tracked_run(*args: Any, **kwargs: Any) -> Any:
        nonlocal active, max_active
        with guard:
            active += 1
            max_active = max(max_active, active)
        try:
            time.sleep(0.05)
            return orig_run(*args, **kwargs)
        finally:
            with guard:
                active -= 1

    monkeypatch.setattr(services.film_runner, "run", tracked_run)
    monkeypatch.setattr(controller, "get_services", lambda: services)

    try:
        j1 = controller.start_run("storyboards/story.json")["job_id"]
        j2 = controller.start_run("storyboards/story.json")["job_id"]

        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            s1 = controller.get_job(j1)["status"]
            s2 = controller.get_job(j2)["status"]
            if s1 in {"succeeded", "failed"} and s2 in {"succeeded", "failed"}:
                break
            time.sleep(0.05)

        assert controller.get_job(j1)["status"] == "succeeded"
        assert controller.get_job(j2)["status"] == "succeeded"
        assert max_active == 1
    finally:
        controller.shutdown()


def test_web_html_accessibility_responsive_and_xss_escaping() -> None:
    page = render_studio_html('tok"><script>alert(1)</script>')
    assert '<meta name="viewport"' in page
    assert "@media (max-width: 768px)" in page
    assert 'aria-labelledby="submit-heading"' in page
    assert 'role="status" aria-live="polite"' in page
    assert '<label for="story-prompt">' in page
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page


def test_web_optional_dependency_isolation_and_cli_behavior(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)

    # Ensure core CLI still works without fastapi/uvicorn installed
    runner = CliRunner()
    res_validate = runner.invoke(app, ["validate", str(ws / "storyboards" / "story.json")])
    assert res_validate.exit_code == 0, res_validate.output

    # Guarded startup fails cleanly when fastapi/uvicorn are unavailable
    monkeypatch.setitem(sys.modules, "fastapi", None)
    monkeypatch.setitem(sys.modules, "uvicorn", None)
    with pytest.raises(RuntimeError, match="pip install -e '\\.\\[web\\]'"):
        create_web_app(workspace_root=ws)

    res_web = runner.invoke(app, ["web"])
    assert res_web.exit_code == 2
    assert "pip install -e '.[web]'" in res_web.output


def test_create_web_app_registers_routes_with_mocked_fastapi(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)
    routes: list[tuple[str, str]] = []

    class FakeState:
        pass

    class FakeFastAPI:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs
            self.state = FakeState()

        def get(self, path: str, **kwargs: Any) -> Any:
            def decorator(fn: Any) -> Any:
                routes.append(("GET", path))
                return fn

            return decorator

        def post(self, path: str, **kwargs: Any) -> Any:
            def decorator(fn: Any) -> Any:
                routes.append(("POST", path))
                return fn

            return decorator

    fake_fastapi = py_types.ModuleType("fastapi")
    fake_fastapi.FastAPI = FakeFastAPI  # type: ignore[attr-defined]
    fake_fastapi.Header = lambda **kw: None  # type: ignore[attr-defined]
    fake_fastapi.Query = lambda *a, **kw: None  # type: ignore[attr-defined]
    fake_fastapi.Request = object  # type: ignore[attr-defined]

    fake_responses = py_types.ModuleType("fastapi.responses")
    fake_responses.FileResponse = object  # type: ignore[attr-defined]
    fake_responses.HTMLResponse = object  # type: ignore[attr-defined]
    fake_responses.JSONResponse = object  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "fastapi", fake_fastapi)
    monkeypatch.setitem(sys.modules, "fastapi.responses", fake_responses)

    fake_app = create_web_app(workspace_root=ws)
    assert isinstance(fake_app.state.controller, HeritageShortWebController)
    assert ("GET", "/") in routes
    assert ("GET", "/api/health") in routes
    assert ("GET", "/api/storyboards") in routes
    assert ("POST", "/api/drafts") in routes
    assert ("POST", "/api/drafts/approve") in routes
    assert ("POST", "/api/plan") in routes
    assert ("POST", "/api/runs") in routes
    assert ("GET", "/api/jobs/{job_id}") in routes
    assert ("GET", "/api/artifacts") in routes
    fake_app.state.controller.shutdown()


def test_web_controller_bounded_job_queue_and_clean_shutdown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)
    controller = HeritageShortWebController(workspace_root=ws)
    gate = threading.Event()
    services = controller.get_services()

    def blocked_run(*args: Any, **kwargs: Any) -> Any:
        gate.wait(timeout=5.0)
        raise RuntimeError("cancelled")

    monkeypatch.setattr(services.film_runner, "run", blocked_run)
    monkeypatch.setattr(controller, "get_services", lambda: services)

    try:
        # Fill active queue up to MAX_ACTIVE_JOBS
        job_ids = [
            controller.start_run("storyboards/story.json")["job_id"]
            for _ in range(MAX_ACTIVE_JOBS)
        ]
        assert len(job_ids) == MAX_ACTIVE_JOBS

        # Next submission is rejected cleanly
        with pytest.raises(RuntimeError, match="Too many active or queued runs"):
            controller.start_run("storyboards/story.json")

        # Release running job and verify clean shutdown marks any unstarted queued jobs failed
        gate.set()
        controller.shutdown()

        with pytest.raises(RuntimeError, match="shutting down"):
            controller.start_run("storyboards/story.json")

        for jid in job_ids:
            assert controller.get_job(jid)["status"] in {"succeeded", "failed"}

        # Verify completed job history pruning respects MAX_RETAINED_JOBS
        with controller._jobs_lock:
            controller._shutting_down = False
            for idx in range(MAX_RETAINED_JOBS + 15):
                controller._jobs[f"job_done_{idx}"] = {
                    "job_id": f"job_done_{idx}",
                    "status": "succeeded",
                }
            controller._prune_completed_jobs_locked()
            assert len(controller._jobs) < MAX_RETAINED_JOBS
    finally:
        gate.set()
        controller.shutdown()


def test_real_fastapi_uvicorn_http_smoke_and_shutdown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uvicorn = pytest.importorskip("uvicorn")
    pytest.importorskip("fastapi")

    ws = _setup_workspace(tmp_path, monkeypatch)
    monkeypatch.setenv("FAL_KEY", "fal-runtime-secret-token")

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = int(sock.getsockname()[1])

    web_app = create_web_app(workspace_root=ws)
    config = uvicorn.Config(web_app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}"

    def _http(
        path: str,
        *,
        method: str = "GET",
        body: dict[str, Any] | None = None,
        csrf: str | None = None,
    ) -> tuple[int, str, bytes]:
        headers: dict[str, str] = {}
        data: bytes | None = None
        if csrf is not None:
            headers["X-Heritage-CSRF"] = csrf
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            base_url + path,
            data=data,
            headers=headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(req, timeout=10.0) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.headers.get("Content-Type", ""), exc.read()

    try:
        # Wait for real Uvicorn server readiness
        deadline = time.monotonic() + 10.0
        ready = False
        while time.monotonic() < deadline:
            try:
                status, _, raw = _http("/api/health")
                if status == 200 and json.loads(raw.decode("utf-8")).get("status") == "ok":
                    ready = True
                    break
            except Exception:
                time.sleep(0.05)
        assert ready, "Real Uvicorn server did not become ready in time"

        # 1. Studio HTML page loads and embeds CSRF token
        status, ctype, html_bytes = _http("/")
        assert status == 200
        assert "text/html" in ctype
        html_text = html_bytes.decode("utf-8")
        assert "Heritage Short — Family Film Studio" in html_text
        match = re.search(r'const CSRF = "([^"]+)";', html_text)
        assert match is not None
        csrf_token = match.group(1)

        # 2. Listing works without CSRF (read-only)
        status, _, list_raw = _http("/api/storyboards")
        assert status == 200
        listed = json.loads(list_raw.decode("utf-8"))["storyboards"]
        assert any(item["path"] == "storyboards/story.json" for item in listed)

        # 3. CSRF enforcement on POST routes
        status, _, _ = _http(
            "/api/storyboards/validate",
            method="POST",
            body={"storyboard_path": "storyboards/story.json"},
        )
        assert status == 403
        status, _, _ = _http(
            "/api/storyboards/validate",
            method="POST",
            body={"storyboard_path": "storyboards/story.json"},
            csrf="invalid-csrf",
        )
        assert status == 403

        # 4. Valid CSRF validation and planning
        status, _, val_raw = _http(
            "/api/storyboards/validate",
            method="POST",
            body={"storyboard_path": "storyboards/story.json"},
            csrf=csrf_token,
        )
        assert status == 200
        assert json.loads(val_raw.decode("utf-8"))["valid"] is True

        status, _, plan_raw = _http(
            "/api/plan",
            method="POST",
            body={"storyboard_path": "storyboards/story.json"},
            csrf=csrf_token,
        )
        assert status == 200
        plan_data = json.loads(plan_raw.decode("utf-8"))
        assert plan_data["resource_estimate"]["is_estimate"] is True
        assert plan_data["resource_estimate"]["estimated_cost_usd"] == 0.0

        # 5. Path confinement & no secret/host-path/stacktrace leakage
        status, _, err_raw = _http("/api/storyboards/detail?path=../outside.json")
        assert status == 403
        err_text = err_raw.decode("utf-8")
        assert str(ws.resolve()) not in err_text
        assert "fal-runtime-secret-token" not in err_text
        assert "Traceback" not in err_text

        status, _, art_err = _http("/api/artifacts?path=storyboards/story.json")
        assert status == 403
        assert "Traceback" not in art_err.decode("utf-8")

        # 6. Draft creation, approval gate, approval, and background film run
        status, _, draft_raw = _http(
            "/api/drafts",
            method="POST",
            body={"story_prompt": "Grandfather tended olive trees at sunrise."},
            csrf=csrf_token,
        )
        assert status == 200
        draft_path = json.loads(draft_raw.decode("utf-8"))["draft_storyboard_path"]

        status, _, blocked_raw = _http(
            "/api/runs",
            method="POST",
            body={"storyboard_path": draft_path},
            csrf=csrf_token,
        )
        assert status == 409
        assert "not approved" in json.loads(blocked_raw.decode("utf-8"))["message"]

        status, _, _ = _http(
            "/api/drafts/approve",
            method="POST",
            body={"storyboard_path": draft_path},
            csrf=csrf_token,
        )
        assert status == 200

        status, _, run_raw = _http(
            "/api/runs",
            method="POST",
            body={"storyboard_path": "storyboards/story.json"},
            csrf=csrf_token,
        )
        assert status == 200
        job_id = json.loads(run_raw.decode("utf-8"))["job_id"]

        job_deadline = time.monotonic() + 30.0
        job_payload: dict[str, Any] = {}
        while time.monotonic() < job_deadline:
            j_status, _, j_raw = _http(f"/api/jobs/{urllib.parse.quote(job_id)}")
            assert j_status == 200
            job_payload = json.loads(j_raw.decode("utf-8"))
            if job_payload["status"] in {"succeeded", "failed"}:
                break
            time.sleep(0.05)

        assert job_payload["status"] == "succeeded", job_payload
        run_id = job_payload["result"]["run_id"]
        video_rel = job_payload["result"]["output_video_path"]

        r_status, _, _ = _http(f"/api/runs/{urllib.parse.quote(run_id)}")
        assert r_status == 200

        a_status, a_ctype, a_bytes = _http(
            "/api/artifacts?path=" + urllib.parse.quote(video_rel)
        )
        assert a_status == 200
        assert a_ctype == "video/mp4"
        assert len(a_bytes) > 0
    finally:
        server.should_exit = True
        thread.join(timeout=10.0)
        assert not thread.is_alive()
        assert web_app.state.controller._shutting_down is True
