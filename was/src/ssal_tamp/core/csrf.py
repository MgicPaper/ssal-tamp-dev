"""CSRF defence for cookie-authenticated API calls (ARCHITECTURE.md 5-6).

SameSite=Lax already stops most cross-site POSTs; this middleware additionally requires
every state-changing /api request to carry an `Origin` (or, failing that, `Referer`)
header whose origin is trusted. `/api/store/` is exempt: it is machine-to-machine,
authenticated by `X-Store-Key` rather than cookies, so it is not CSRF-able.
"""

from collections.abc import Iterable

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from ssal_tamp.core.config import normalize_origin
from ssal_tamp.core.errors import AppError, error_response

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
EXEMPT_PREFIXES = ("/api/store/",)


def _is_protected(method: str, path: str) -> bool:
    if method not in UNSAFE_METHODS or not path.startswith("/api/"):
        return False
    return not any(path.startswith(p) or path == p.rstrip("/") for p in EXEMPT_PREFIXES)


def request_origin(headers: Headers) -> str | None:
    """Origin of the request from `Origin`, falling back to `Referer`. A present but
    unparsable/"null" Origin is NOT replaced by Referer."""
    origin = headers.get("origin")
    if origin is not None:
        return normalize_origin(origin)
    referer = headers.get("referer")
    if referer is not None:
        return normalize_origin(referer)
    return None


class CsrfOriginMiddleware:
    """Pure ASGI middleware; rejects with 403 CSRF_REJECTED in the standard envelope."""

    def __init__(self, app: ASGIApp, trusted_origins: Iterable[str]) -> None:
        self.app = app
        self.trusted_origins = frozenset(trusted_origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and _is_protected(scope["method"], scope["path"]):
            origin = request_origin(Headers(scope=scope))
            if origin is None or origin not in self.trusted_origins:
                err = AppError.csrf_rejected()
                response = error_response(err.code, err.http_status, err.message)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
