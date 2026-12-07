"""Shared auth dependencies. This is the interface other packages import.

Other code (and tests) should depend on these via FastAPI `Depends` and override
them with `app.dependency_overrides` in tests.

Sliding expiry: `get_optional_user` takes FastAPI's per-request `Response` parameter.
When a valid session has less than half its TTL left, it extends `expires_at`, commits,
and calls `set_cookie` on that Response; FastAPI merges those headers into the final
response. Caveat (FastAPI behaviour): if an endpoint returns a `Response` object itself
(RedirectResponse, JSONResponse, ...) those merged headers are dropped. The DB expiry is
still extended, but the browser cookie's Max-Age is not, so prefer returning models from
authenticated endpoints (all current ones do). Only one DB write happens per half-TTL.

Cookie name: `SESSION_COOKIE_NAME` ("sst_session") is the plain-http dev name. With
Secure cookies (https PUBLIC_BASE_URL or prod) the cookie is `__Host-sst_session`; use
`session_cookie_name(settings)` to get the effective name.
"""

from fastapi import Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ssal_tamp.auth.session_service import (
    SESSION_COOKIE_NAME,
    capped_expiry,
    find_active_session,
    needs_refresh,
    session_cookie_name,
    set_session_cookie,
)
from ssal_tamp.core.config import Settings, get_settings
from ssal_tamp.core.db import get_session
from ssal_tamp.core.errors import AppError
from ssal_tamp.models import User
from ssal_tamp.models.base import utcnow

__all__ = [
    "SESSION_COOKIE_NAME",
    "get_current_user",
    "get_optional_user",
    "session_cookie_name",
]


async def get_optional_user(
    request: Request,
    db: AsyncSession = Depends(get_session),
    *,
    response: Response,
    settings: Settings = Depends(get_settings),
) -> User | None:
    """Return the logged-in user from the session cookie, or None.

    Returns None for a missing, unknown, expired or revoked session and for a
    user whose `deleted_at` is set.
    """
    # Only the effective name is read: with Secure cookies that is `__Host-sst_session`,
    # so a planted unprefixed `sst_session` is ignored.
    token = request.cookies.get(session_cookie_name(settings))
    if not token:
        return None
    now = utcnow()
    active = await find_active_session(db, token, settings, now)
    if active is None:
        return None
    if needs_refresh(active.session, settings, now):
        new_expiry = capped_expiry(active.session.created_at, settings, now)
        active.session.expires_at = new_expiry
        await db.commit()
        set_session_cookie(response, token, settings, new_expiry, now)
    return active.user


async def get_current_user(user: User | None = Depends(get_optional_user)) -> User:
    """Return the logged-in user or raise UNAUTHORIZED (401)."""
    if user is None:
        raise AppError.unauthorized()
    return user
