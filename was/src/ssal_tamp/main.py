"""FastAPI application entry point."""

import logging

import uvicorn
from fastapi import FastAPI

from ssal_tamp.admin.router import router as admin_router
from ssal_tamp.auth.router import account_router, dev_router
from ssal_tamp.auth.router import router as auth_router
from ssal_tamp.core.config import get_settings
from ssal_tamp.core.csrf import CsrfOriginMiddleware
from ssal_tamp.core.errors import register_error_handlers
from ssal_tamp.core.middleware import SecurityHeadersMiddleware
from ssal_tamp.core.openapi import APP_DESCRIPTION, OPENAPI_TAGS
from ssal_tamp.customer.router import me_router, stamps_router
from ssal_tamp.public.router import router as public_router
from ssal_tamp.schemas import ErrorResponse, HealthResponse
from ssal_tamp.store.router import router as store_router

logger = logging.getLogger(__name__)


def create_app() -> FastAPI:
    settings = get_settings()
    docs_enabled = settings.docs_enabled
    app = FastAPI(
        title="ssal-tamp",
        version="0.1.0",
        description=APP_DESCRIPTION,
        openapi_tags=OPENAPI_TAGS,
        docs_url="/api/docs" if docs_enabled else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if docs_enabled else None,
        responses={422: {"model": ErrorResponse}},
    )
    register_error_handlers(app)
    # Added first so SecurityHeadersMiddleware (outermost) also wraps CSRF 403s.
    app.add_middleware(CsrfOriginMiddleware, trusted_origins=settings.csrf_trusted_origins)
    app.add_middleware(SecurityHeadersMiddleware)

    for router in (
        auth_router,
        account_router,
        store_router,
        stamps_router,
        me_router,
        public_router,
        admin_router,
    ):
        app.include_router(router)
    if settings.dev_login_active:
        # Not registered at all otherwise, so the path 404s in test/prod.
        logger.warning(
            "DEV LOGIN IS ENABLED: POST /api/auth/dev/login lets anyone log in as any "
            "user. Never run this configuration on a shared or public host."
        )
        if settings.dev_login_on_lan:
            logger.warning(
                "DEV LOGIN IS EXPOSED ON THE LAN (%s): anyone on this network can log in "
                "as any user.",
                settings.public_base_url,
            )
        app.include_router(dev_router)
    elif settings.dev_login_enabled:
        logger.warning(
            "DEV_LOGIN_ENABLED is set but ignored (requires APP_ENV=dev and a loopback "
            "PUBLIC_BASE_URL, or a private-network IP with "
            "DEV_LOGIN_ALLOW_PRIVATE_NETWORK=true)."
        )

    @app.get(
        "/api/health",
        response_model=HealthResponse,
        tags=["health"],
        summary="헬스 체크",
        description='서버가 떠 있으면 `200 {"status": "ok"}`. DB는 확인하지 않는다.',
    )
    async def health() -> HealthResponse:
        return HealthResponse(status="ok")

    return app


app = create_app()


def run() -> None:
    """`ssal-tamp` console script: dev server on localhost."""
    uvicorn.run("ssal_tamp.main:app", host="127.0.0.1", port=8000)
