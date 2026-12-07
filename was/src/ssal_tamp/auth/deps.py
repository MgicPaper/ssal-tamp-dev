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
"""

from fastapi import Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ssal_tamp.auth.session_service import (
    SESSION_COOKIE_NAME,
    find_active_session,
    needs_refresh,
    session_ttl,
    set_session_cookie,
)
from ssal_tamp.core.config import Settings, get_settings
from ssal_tamp.core.db import get_session
from ssal_tamp.core.errors import AppError
from ssal_tamp.models import User
from ssal_tamp.models.base import utcnow

__all__ = ["SESSION_COOKIE_NAME", "get_current_user", "get_optional_user"]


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
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        return None
    now = utcnow()
    active = await find_active_session(db, token, now)
    if active is None:
        return None
    if needs_refresh(active.session, settings, now):
        active.session.expires_at = now + session_ttl(settings)
        await db.commit()
        set_session_cookie(response, token, settings)
    return active.user


async def get_current_user(user: User | None = Depends(get_optional_user)) -> User:
    """Return the logged-in user or raise UNAUTHORIZED (401)."""
    if user is None:
        raise AppError.unauthorized()
    return user
