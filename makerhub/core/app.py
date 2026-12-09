"""FastAPI application factory, error handlers, CSRF middleware, health probes, and SPA hosting."""

from __future__ import annotations

from contextlib import asynccontextmanager
import importlib
import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response

from makerhub.core import auth, users
from makerhub.core.config import Settings, app_version, get_settings
from makerhub.core.db import get_engine, schema_is_current, session_scope
from makerhub.core.errors import CsrfOriginMismatch, MakerHubError
from makerhub.core.logs import log_event, prune_logs
from makerhub.core.redact import redact

_REPO_ROOT = Path(__file__).resolve().parents[2]
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

ROUTER_MODULES: tuple[str, ...] = (
    "makerhub.core.api",
    "makerhub.accounts.api",
    "makerhub.jobs.api",
    "makerhub.archive.api",
    "makerhub.verification.api",
    "makerhub.library.api",
    "makerhub.subscriptions.api",
    "makerhub.refresh.api",
    "makerhub.local_import.api",
    "makerhub.sharing.api",
)

PUBLIC_API_PATHS: frozenset[str] = frozenset(
    {
        "/api/auth/login",
        "/api/auth/logout",
        "/api/auth/me",
        "/api/health/live",
        "/api/public/health/ready",
        "/api/public/makerhub/ping",
    }
)

_health_router = APIRouter(tags=["health"])


@_health_router.get("/api/health/live")
def health_live() -> dict[str, str]:
    """Liveness probe."""
    return {"status": "ok"}


@_health_router.get("/api/public/health/ready")
def health_ready() -> JSONResponse:
    """Readiness probe verifying database connectivity and Alembic schema head."""
    settings = get_settings()
    db_ready = False
    schema_current = False
    try:
        engine = get_engine()
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        db_ready = True
        schema_current = bool(schema_is_current(engine))
    except Exception:
        db_ready = False
        schema_current = False

    ready = db_ready and schema_current
    payload = {
        "ready": ready,
        "role": settings.role,
        "version": app_version(),
        "database": {
            "ready": db_ready,
            "schema_current": schema_current,
        },
    }
    return JSONResponse(status_code=200 if ready else 503, content=payload)


@_health_router.get("/api/public/makerhub/ping")
def makerhub_ping() -> dict[str, Any]:
    """Public MakerHub share protocol discovery endpoint."""
    return {"makerhub": True, "app_version": app_version()}


def webui_dist_dir() -> Path:
    """Resolve the built WebUI dist directory from env or repository default."""
    override = os.environ.get("MAKERHUB_WEBUI_DIST", "").strip()
    if override:
        return Path(override)
    return _REPO_ROOT / "webui" / "dist"


def uvicorn_options(settings: Settings) -> dict[str, Any]:
    """Build Uvicorn proxy header options from ``settings.trusted_proxies``."""
    proxies = [item.strip() for item in settings.trusted_proxies if item.strip()]
    if proxies and all("*" not in item and not item.endswith("/0") for item in proxies):
        return {
            "proxy_headers": True,
            "forwarded_allow_ips": ",".join(proxies),
        }
    return {
        "proxy_headers": False,
        "forwarded_allow_ips": None,
    }


def _error_response(
    status_code: int,
    *,
    code: str,
    message: str,
    detail: dict[str, Any] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "code": code,
                "message": message,
                "detail": redact(detail or {}),
            }
        },
    )


def _apply_cache_headers(request: Request, response: Response) -> Response:
    path = request.url.path
    if path.startswith("/assets/"):
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    elif path.startswith("/api/") or response.headers.get("content-type", "").startswith("text/html"):
        response.headers["Cache-Control"] = "no-store"
    return response


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    settings = get_settings()
    if settings.role == "app":
        bootstrap_result = None
        with session_scope() as session:
            bootstrap_result = users.ensure_admin(
                session,
                config_dir=settings.config_dir,
                env_password=os.environ.get("MAKERHUB_ADMIN_PASSWORD"),
            )
            prune_logs(session)
        if bootstrap_result is not None and bootstrap_result.source == "generated":
            log_event(
                "auth",
                "warning",
                "已生成管理员初始密码",
                path=str(bootstrap_result.bootstrap_path),
            )
    yield


def _register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(MakerHubError)
    async def _handle_makerhub_error(_request: Request, exc: MakerHubError) -> JSONResponse:
        return JSONResponse(status_code=exc.http_status, content={"error": exc.to_dict()})

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return _error_response(
            422,
            code="validation_error",
            message="请求参数校验失败。",
            detail={"errors": jsonable_encoder(exc.errors())},
        )

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_exception(
        _request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        message = str(exc.detail) if exc.detail else "请求失败。"
        return _error_response(
            exc.status_code,
            code=f"http_{exc.status_code}",
            message=message,
        )

    @app.exception_handler(Exception)
    async def _handle_unhandled_exception(request: Request, exc: Exception) -> JSONResponse:
        log_event(
            "app",
            "error",
            "未处理异常",
            exc_type=type(exc).__name__,
            path=request.url.path,
        )
        return _error_response(
            500,
            code="internal_error",
            message="服务器内部错误。",
        )


def _register_spa(app: FastAPI, dist_dir: Path) -> None:
    if not dist_dir.is_dir():
        return

    assets_dir = dist_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    dist_root = dist_dir.resolve()
    index_html = dist_root / "index.html"

    @app.get("/{full_path:path}", include_in_schema=False)
    def _spa_fallback(full_path: str) -> Response:
        if full_path == "api" or full_path.startswith("api/"):
            raise StarletteHTTPException(status_code=404)
        if full_path:
            candidate = (dist_root / full_path).resolve()
            if candidate.is_relative_to(dist_root) and candidate.is_file():
                return FileResponse(candidate)
        if index_html.is_file():
            return FileResponse(index_html, media_type="text/html")
        raise StarletteHTTPException(status_code=404)


def create_app() -> FastAPI:
    """Create and configure the MakerHub FastAPI application."""
    app = FastAPI(title="MakerHub", version=app_version(), lifespan=_lifespan)
    _register_exception_handlers(app)

    @app.middleware("http")
    async def _csrf_and_cache_middleware(request: Request, call_next) -> Response:
        path = request.url.path
        if (
            request.method in _MUTATING_METHODS
            and path.startswith("/api/")
            and not path.startswith("/api/public/")
            and request.cookies.get(auth.SESSION_COOKIE_NAME)
            and not auth.extract_api_token(request)
            and not auth.csrf_origin_ok(request)
        ):
            err = CsrfOriginMismatch()
            response = JSONResponse(status_code=err.http_status, content={"error": err.to_dict()})
            return _apply_cache_headers(request, response)

        response = await call_next(request)
        return _apply_cache_headers(request, response)

    app.include_router(_health_router)
    for module_path in ROUTER_MODULES:
        app.include_router(importlib.import_module(module_path).router)

    _register_spa(app, webui_dist_dir())
    return app
