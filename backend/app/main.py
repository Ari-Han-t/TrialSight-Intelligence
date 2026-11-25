from __future__ import annotations

import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import ask, auth, connect, documents, health, projects, search, transcribe, work
from app.core.config import get_settings
from app.core.errors import AppError, RateLimitedError
from app.core.logging import configure_logging, request_id_var
from app.mcp_api import oauth
from app.mcp_api import server as mcp_server
from app.services import ingestion
from app.work import runner as work_runner

log = logging.getLogger("app")


def create_app() -> FastAPI:
    settings = get_settings()
    mcp_asgi, mcp = mcp_server.build()
    configure_logging(settings.log_level, json_logs=settings.is_production)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        try:
            n = ingestion.fail_interrupted_jobs()
            if n:
                log.warning("marked interrupted ingestion jobs as failed", extra={"count": n})
        except Exception:
            log.exception("could not reconcile ingestion jobs on startup")
        try:
            work_runner.fail_interrupted_jobs()
        except Exception:
            log.exception("could not reconcile work jobs on startup")
        async with mcp.session_manager.run():  # the MCP transport needs its session manager for the app's lifetime
            yield
        ingestion.get_runner().shutdown()
        work_runner.get_runner().shutdown()

    app = FastAPI(
        title="TrialSight API",
        version="2.0.0",
        lifespan=lifespan,
        description=(
            "Evidence workbench for clinical-trial literature: cited agent answers, evidence tables, risk of bias, reports. "
            "Outputs must be verified against the cited sources. Not medical advice."
        ),
    )
    app.add_middleware(
        CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"], allow_headers=["*"],
        allow_credentials=False,
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        token = request_id_var.set(rid)
        t0 = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            request_id_var.reset(token)
        response.headers["X-Request-ID"] = rid
        log.info(
            "request",
            extra={"method": request.method, "path": request.url.path, "status": response.status_code,
                   "ms": int((time.perf_counter() - t0) * 1000)},
        )
        return response

    def error_body(code: str, message: str, details=None) -> dict:
        body: dict = {"error": {"code": code, "message": message}}
        if details is not None:
            body["error"]["details"] = details
        return body

    @app.exception_handler(AppError)
    async def app_error(_: Request, exc: AppError):
        headers = {"Retry-After": str(exc.retry_after)} if isinstance(exc, RateLimitedError) else None
        return JSONResponse(error_body(exc.code, exc.message), status_code=exc.status_code, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        details = [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()]
        return JSONResponse(error_body("validation_error", "Invalid request", details), status_code=422)

    @app.exception_handler(Exception)
    async def unhandled(_: Request, exc: Exception):
        log.exception("unhandled error")
        return JSONResponse(error_body("internal_error", "Internal server error"), status_code=500)

    for r in (health.router, auth.router, projects.router, documents.router, search.router, ask.router, work.router, transcribe.router, connect.router):
        app.include_router(r)

    # --- Claude integration: OAuth 2.1 authorization server (/oauth), discovery documents and the MCP endpoint ---
    app.mount("/oauth", oauth.build_app())

    @app.get("/.well-known/oauth-authorization-server", include_in_schema=False)
    @app.get("/.well-known/oauth-authorization-server/oauth", include_in_schema=False)
    def oauth_as_metadata(request: Request):
        return JSONResponse(oauth.authorization_server_metadata(oauth.public_origin(request.headers, request.url.scheme)))

    @app.get("/.well-known/oauth-protected-resource", include_in_schema=False)
    @app.get("/.well-known/oauth-protected-resource/mcp", include_in_schema=False)
    def oauth_resource_metadata(request: Request):
        return JSONResponse(oauth.protected_resource_metadata(oauth.public_origin(request.headers, request.url.scheme)))

    # Exactly /mcp (no trailing slash): a Mount would answer /mcp with a redirect to /mcp/, which MCP clients do not follow.
    app.add_route("/mcp", mcp_asgi, methods=["GET", "POST", "DELETE"])
    return app


app = create_app()
