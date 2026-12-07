"""CSRF defence for cookie-authenticated API calls (ARCHITECTURE.md 5-6).

SameSite=Lax already stops most cross-site POSTs; this middleware additionally requires
every state-changing /api request to carry an `Origin` (or, failing that, `Referer`)
header whose origin is trusted. A request under `/api/store/` that carries an
`X-Store-Key` header is exempt: it is machine-to-machine and key-authenticated, and a
browser cannot attach that custom header cross-site without a CORS preflight (none is
configured). `/api/store/` requests WITHOUT the header (e.g. a future cookie-authenticated
store admin route) are checked like everything else. Kakao's unlink webhook
(`/api/auth/kakao/unlink-webhook`, exact path) is exempt: it is server to server and
authenticated by the Kakao admin key.
"""

from collections.abc import Iterable

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from ssal_tamp.core.config import normalize_origin
from ssal_tamp.core.errors import AppError, error_response

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
STORE_PREFIX = "/api/store/"
STORE_KEY_HEADER = "x-store-key"
# Server-to-server endpoints authenticated by their own secret, exempt by exact path.
EXEMPT_PATHS = frozenset({"/api/auth/kakao/unlink-webhook"})


def _is_protected(method: str, path: str, headers: Headers) -> bool:
    if method not in UNSAFE_METHODS or not path.startswith("/api/"):
        return False
    if path in EXEMPT_PATHS:
        return False
    is_store_path = path.startswith(STORE_PREFIX) or path == STORE_PREFIX.rstrip("/")
    return not (is_store_path and STORE_KEY_HEADER in headers)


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
        if scope["type"] == "http":
            headers = Headers(scope=scope)
            if not _is_protected(scope["method"], scope["path"], headers):
                await self.app(scope, receive, send)
                return
            origin = request_origin(headers)
            if origin is None or origin not in self.trusted_origins:
                err = AppError.csrf_rejected()
                response = error_response(err.code, err.http_status, err.message)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
