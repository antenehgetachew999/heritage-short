from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from heritage_short.domain.errors import DomainValidationError, SchemaValidationError
from heritage_short.interfaces.web.controller import HeritageShortWebController
from heritage_short.interfaces.web.security import WebSecurityError
from heritage_short.interfaces.web.templates import render_studio_html

_MEDIA_TYPES = {
    ".mp4": "video/mp4",
    ".wav": "audio/wav",
    ".png": "image/png",
    ".srt": "text/plain; charset=utf-8",
    ".json": "application/json; charset=utf-8",
}


def create_web_app(workspace_root: Path | None = None) -> Any:
    try:
        from fastapi import FastAPI, Header, Query, Request
        from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
    except ImportError as exc:
        raise RuntimeError(
            "Optional web dependencies are not installed. "
            "Install them with: pip install -e '.[web]'"
        ) from exc

    controller = HeritageShortWebController(workspace_root=workspace_root)

    @asynccontextmanager
    async def lifespan(_app: Any) -> AsyncIterator[None]:
        try:
            yield
        finally:
            controller.shutdown()

    app = FastAPI(
        title="Heritage Short Studio",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.controller = controller

    def _error_response(status_code: int, exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=status_code,
            content={
                "error": type(exc).__name__,
                "message": controller.sanitize_error_message(exc),
            },
        )

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        return HTMLResponse(content=render_studio_html(controller.csrf_token))

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/storyboards")
    def list_storyboards() -> Any:
        try:
            return controller.list_storyboards()
        except Exception as exc:
            return _error_response(400, exc)

    @app.get("/api/storyboards/detail")
    def get_storyboard_detail(path: str = Query(...)) -> Any:
        try:
            return controller.get_storyboard_detail(path)
        except WebSecurityError as exc:
            return _error_response(403, exc)
        except FileNotFoundError as exc:
            return _error_response(404, exc)
        except Exception as exc:
            return _error_response(400, exc)

    @app.post("/api/drafts")
    async def create_draft(
        request: Request,
        x_heritage_csrf: str | None = Header(default=None),
    ) -> Any:
        try:
            controller.verify_csrf(x_heritage_csrf)
            body = await request.json()
            return controller.create_draft(body.get("story_prompt", ""))
        except WebSecurityError as exc:
            return _error_response(403, exc)
        except Exception as exc:
            return _error_response(400, exc)

    @app.post("/api/storyboards/validate")
    async def validate_storyboard(
        request: Request,
        x_heritage_csrf: str | None = Header(default=None),
    ) -> Any:
        try:
            controller.verify_csrf(x_heritage_csrf)
            body = await request.json()
            return controller.validate_storyboard(body.get("storyboard_path", ""))
        except WebSecurityError as exc:
            return _error_response(403, exc)
        except FileNotFoundError as exc:
            return _error_response(404, exc)
        except (SchemaValidationError, DomainValidationError) as exc:
            return _error_response(422, exc)
        except Exception as exc:
            return _error_response(400, exc)

    @app.post("/api/storyboards/save")
    async def save_storyboard(
        request: Request,
        x_heritage_csrf: str | None = Header(default=None),
    ) -> Any:
        try:
            controller.verify_csrf(x_heritage_csrf)
            body = await request.json()
            return controller.save_storyboard(
                body.get("storyboard_path", ""),
                body.get("storyboard", {}),
            )
        except WebSecurityError as exc:
            return _error_response(403, exc)
        except (SchemaValidationError, DomainValidationError) as exc:
            return _error_response(422, exc)
        except Exception as exc:
            return _error_response(400, exc)

    @app.post("/api/drafts/approve")
    async def approve_draft(
        request: Request,
        x_heritage_csrf: str | None = Header(default=None),
    ) -> Any:
        try:
            controller.verify_csrf(x_heritage_csrf)
            body = await request.json()
            return controller.approve_draft(body.get("storyboard_path", ""))
        except WebSecurityError as exc:
            return _error_response(403, exc)
        except FileNotFoundError as exc:
            return _error_response(404, exc)
        except Exception as exc:
            return _error_response(400, exc)

    @app.post("/api/plan")
    async def plan_storyboard(
        request: Request,
        x_heritage_csrf: str | None = Header(default=None),
    ) -> Any:
        try:
            controller.verify_csrf(x_heritage_csrf)
            body = await request.json()
            return controller.plan_and_estimate(body.get("storyboard_path", ""))
        except WebSecurityError as exc:
            return _error_response(403, exc)
        except FileNotFoundError as exc:
            return _error_response(404, exc)
        except (SchemaValidationError, DomainValidationError) as exc:
            return _error_response(422, exc)
        except Exception as exc:
            return _error_response(400, exc)

    @app.post("/api/runs")
    async def start_run(
        request: Request,
        x_heritage_csrf: str | None = Header(default=None),
    ) -> Any:
        try:
            controller.verify_csrf(x_heritage_csrf)
            body = await request.json()
            return controller.start_run(
                body.get("storyboard_path", ""),
                use_generated_keyframes=bool(body.get("use_generated_keyframes", False)),
                use_generated_videos=bool(body.get("use_generated_videos", False)),
                use_generated_music=bool(body.get("use_generated_music", False)),
                final_export=bool(body.get("final_export", False)),
            )
        except WebSecurityError as exc:
            return _error_response(403, exc)
        except FileNotFoundError as exc:
            return _error_response(404, exc)
        except RuntimeError as exc:
            return _error_response(409, exc)
        except Exception as exc:
            return _error_response(400, exc)

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str) -> Any:
        try:
            return controller.get_job(job_id)
        except WebSecurityError as exc:
            return _error_response(403, exc)
        except KeyError as exc:
            return _error_response(404, exc)

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str) -> Any:
        try:
            return controller.get_run_status(run_id)
        except WebSecurityError as exc:
            return _error_response(403, exc)
        except FileNotFoundError as exc:
            return _error_response(404, exc)

    @app.get("/api/artifacts")
    def get_artifact(path: str = Query(...)) -> Any:
        try:
            artifact_path = controller.resolve_artifact_for_preview(path)
            media_type = _MEDIA_TYPES.get(artifact_path.suffix.lower(), "application/octet-stream")
            return FileResponse(path=str(artifact_path), media_type=media_type)
        except WebSecurityError as exc:
            return _error_response(403, exc)
        except FileNotFoundError as exc:
            return _error_response(404, exc)

    return app


def run_web_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8000,
    workspace_root: Path | None = None,
) -> None:
    try:
        import uvicorn
    except ImportError as exc:
        raise RuntimeError(
            "Optional web dependencies are not installed. "
            "Install them with: pip install -e '.[web]'"
        ) from exc

    app = create_web_app(workspace_root=workspace_root)
    uvicorn.run(app, host=host, port=port, log_level="info")


__all__ = ["create_web_app", "run_web_server"]
