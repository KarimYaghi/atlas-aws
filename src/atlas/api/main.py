"""FastAPI app factory (spec Section 9).

All routes live under /api/v1 behind the bearer-token dependency, except
/healthz. Errors use the envelope {"error": {code, message, detail}}.
"""

from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import HTTPException
from fastapi.responses import JSONResponse

from atlas.api.deps import require_token
from atlas.api.routes import (
    accounts,
    advisor,
    chat,
    collect,
    diff,
    digest,
    enablement,
    exposure,
    graph,
    pricing,
    reachability,
    resources,
    services,
    tags,
    timeline,
)
from atlas.core.graph import NoCollectionError, NodeNotFoundError, RunNotFoundError
from atlas.core.registry import AccountExistsError, AccountNotFoundError
from atlas.logging import setup_logging


def _error_response(status_code: int, code: str, message: str, detail: Any = None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message, "detail": detail}},
    )


def create_app() -> FastAPI:
    setup_logging()
    app = FastAPI(title="ATLAS", version="0.1.0")
    # No CORS middleware: since Phase 7 the web UI is same-origin in both
    # modes (nginx in prod, the Vite dev proxy in dev) — PHASE7_SPEC Section 3.

    api = FastAPI(dependencies=[Depends(require_token)])
    api.include_router(accounts.router)
    api.include_router(collect.router)
    api.include_router(resources.router)
    api.include_router(graph.router)
    api.include_router(reachability.router)
    api.include_router(exposure.router)
    api.include_router(pricing.router)
    api.include_router(chat.router)
    api.include_router(advisor.router)
    api.include_router(services.router)
    api.include_router(enablement.router)
    api.include_router(diff.router)
    api.include_router(timeline.router)
    api.include_router(tags.router)
    api.include_router(digest.router)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    app.mount("/api/v1", api)

    for target in (app, api):

        @target.exception_handler(AccountNotFoundError)
        async def _account_not_found(request: Request, exc: AccountNotFoundError) -> JSONResponse:
            return _error_response(404, "account_not_found", str(exc))

        @target.exception_handler(AccountExistsError)
        async def _account_exists(request: Request, exc: AccountExistsError) -> JSONResponse:
            return _error_response(409, "account_exists", str(exc))

        @target.exception_handler(NoCollectionError)
        async def _no_collection(request: Request, exc: NoCollectionError) -> JSONResponse:
            return _error_response(404, "no_collection", str(exc))

        @target.exception_handler(NodeNotFoundError)
        async def _node_not_found(request: Request, exc: NodeNotFoundError) -> JSONResponse:
            return _error_response(404, "node_not_found", str(exc))

        @target.exception_handler(RunNotFoundError)
        async def _run_not_found(request: Request, exc: RunNotFoundError) -> JSONResponse:
            return _error_response(404, "run_not_found", str(exc))

        @target.exception_handler(HTTPException)
        async def _http_exc(request: Request, exc: HTTPException) -> JSONResponse:
            return _error_response(exc.status_code, "http_error", str(exc.detail))

    return app


app = create_app()
