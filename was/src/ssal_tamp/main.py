"""FastAPI application entry point."""

import uvicorn
from fastapi import FastAPI

from ssal_tamp.auth.router import router as auth_router
from ssal_tamp.core.config import get_settings
from ssal_tamp.core.errors import register_error_handlers
from ssal_tamp.core.middleware import SecurityHeadersMiddleware
from ssal_tamp.customer.router import me_router, stamps_router
from ssal_tamp.public.router import router as public_router
from ssal_tamp.schemas import ErrorResponse, HealthResponse
from ssal_tamp.store.router import router as store_router


def create_app() -> FastAPI:
    settings = get_settings()
    docs_enabled = settings.app_env != "prod"
    app = FastAPI(
        title="ssal-tamp",
        version="0.1.0",
        docs_url="/api/docs" if docs_enabled else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if docs_enabled else None,
        responses={422: {"model": ErrorResponse}},
    )
    register_error_handlers(app)
    app.add_middleware(SecurityHeadersMiddleware)

    for router in (auth_router, store_router, stamps_router, me_router, public_router):
        app.include_router(router)

    @app.get("/api/health", response_model=HealthResponse, tags=["health"])
    async def health() -> HealthResponse:
        return HealthResponse(status="ok")

    return app


app = create_app()


def run() -> None:
    """`ssal-tamp` console script: dev server on localhost."""
    uvicorn.run("ssal_tamp.main:app", host="127.0.0.1", port=8000)
