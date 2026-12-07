"""Shared auth dependencies. This is the interface other packages import.

The signatures are fixed; the bodies are implemented by the backend-auth task.
Other code (and tests) should depend on these via FastAPI `Depends` and override
them with `app.dependency_overrides` in tests.
"""

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ssal_tamp.core.db import get_session
from ssal_tamp.core.errors import AppError
from ssal_tamp.models import User

SESSION_COOKIE_NAME = "sst_session"


async def get_optional_user(
    request: Request, db: AsyncSession = Depends(get_session)
) -> User | None:
    """Return the logged-in user from the session cookie, or None.

    Must return None for a missing, unknown, expired or revoked session and for a
    user whose `deleted_at` is set.
    """
    return None  # TODO(backend-auth): look up the session by hashed cookie token


async def get_current_user(user: User | None = Depends(get_optional_user)) -> User:
    """Return the logged-in user or raise UNAUTHORIZED (401)."""
    if user is None:
        raise AppError.unauthorized()
    return user
