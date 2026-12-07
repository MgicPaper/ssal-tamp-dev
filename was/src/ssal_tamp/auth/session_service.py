"""Server-side login sessions and user upsert.

The cookie holds a 256-bit random token; the DB stores only its SHA-256 hash
(core.security). Sessions slide: once less than half of SESSION_TTL_DAYS remains,
the next authenticated request pushes `expires_at` out to a full TTL again.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import Response
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ssal_tamp.core.config import Settings
from ssal_tamp.core.security import generate_token, hash_token
from ssal_tamp.models import Session, User
from ssal_tamp.models.base import utcnow

SESSION_COOKIE_NAME = "sst_session"
SESSION_COOKIE_PATH = "/"


def session_ttl(settings: Settings) -> timedelta:
    return timedelta(days=settings.session_ttl_days)


def set_session_cookie(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        SESSION_COOKIE_NAME,
        token,
        max_age=int(session_ttl(settings).total_seconds()),
        path=SESSION_COOKIE_PATH,
        secure=settings.secure_cookies,
        httponly=True,
        samesite="lax",
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        SESSION_COOKIE_NAME,
        path=SESSION_COOKIE_PATH,
        secure=settings.secure_cookies,
        httponly=True,
        samesite="lax",
    )


@dataclass(frozen=True)
class ActiveSession:
    session: Session
    user: User


async def find_active_session(
    db: AsyncSession, token: str, now: datetime | None = None
) -> ActiveSession | None:
    """Unexpired, unrevoked session whose user is not deleted, or None."""
    now = now or utcnow()
    row = (
        await db.execute(
            select(Session, User)
            .join(User, User.id == Session.user_id)
            .where(
                Session.token_hash == hash_token(token),
                Session.revoked_at.is_(None),
                Session.expires_at > now,
                User.deleted_at.is_(None),
            )
        )
    ).first()
    if row is None:
        return None
    return ActiveSession(session=row[0], user=row[1])


def needs_refresh(session: Session, settings: Settings, now: datetime) -> bool:
    return session.expires_at - now < session_ttl(settings) / 2


async def create_session(db: AsyncSession, user: User, settings: Settings) -> str:
    """Add a brand-new session for `user` and return its raw token (caller commits)."""
    token = generate_token()
    db.add(
        Session(
            user_id=user.id,
            token_hash=hash_token(token),
            expires_at=utcnow() + session_ttl(settings),
        )
    )
    return token


async def revoke_session_token(db: AsyncSession, token: str) -> None:
    """Revoke the session for `token` if it exists and is not yet revoked (caller commits)."""
    await db.execute(
        update(Session)
        .where(Session.token_hash == hash_token(token), Session.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )


async def upsert_user(db: AsyncSession, kakao_id: str, nickname: str | None) -> User:
    """Find or create the user for `kakao_id`; reactivate a soft-deleted user. A nickname
    from Kakao overwrites the stored one; None keeps it. Commits."""
    for _ in range(2):
        user = await db.scalar(select(User).where(User.kakao_id == kakao_id))
        if user is None:
            user = User(kakao_id=kakao_id, nickname=nickname)
            db.add(user)
        else:
            user.deleted_at = None
            if nickname is not None:
                user.nickname = nickname
        try:
            await db.commit()
        except IntegrityError:
            # Concurrent first login for the same kakao_id won the insert; retry as update.
            await db.rollback()
            continue
        return user
    raise RuntimeError("could not upsert user")


async def start_login(
    db: AsyncSession,
    response: Response,
    settings: Settings,
    kakao_id: str,
    nickname: str | None,
    previous_token: str | None,
) -> User:
    """Upsert the user, revoke any session the browser already had, and issue a NEW
    session cookie (never reuse a pre-login token: prevents session fixation)."""
    user = await upsert_user(db, kakao_id, nickname)
    if previous_token:
        await revoke_session_token(db, previous_token)
    token = await create_session(db, user, settings)
    await db.commit()
    set_session_cookie(response, token, settings)
    return user
