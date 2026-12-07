"""Server-side login sessions and user upsert.

The cookie holds a 256-bit random token; the DB stores only its SHA-256 hash
(core.security). Sessions slide: once less than half of SESSION_TTL_DAYS remains,
the next authenticated request pushes `expires_at` out to a full TTL again, but never
past `created_at + SESSION_ABSOLUTE_DAYS`; after that the session is dead regardless.

Cookie name: `__Host-sst_session` whenever cookies are Secure (https or prod). The
`__Host-` prefix makes the browser reject the cookie unless it is Secure, Path=/ and has
no Domain, so a MITM on plain http or a sibling subdomain cannot plant one. In plain-http
dev the unprefixed `sst_session` is used. Only the effective name is ever read.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import Response
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ssal_tamp.auth.withdrawal import scrub_user
from ssal_tamp.core.config import Settings
from ssal_tamp.core.security import generate_token, hash_token
from ssal_tamp.models import Session, User
from ssal_tamp.models.base import utcnow

SESSION_COOKIE_NAME = "sst_session"  # plain-http dev name
SECURE_SESSION_COOKIE_NAME = "__Host-sst_session"
SESSION_COOKIE_PATH = "/"


def session_cookie_name(settings: Settings) -> str:
    return SECURE_SESSION_COOKIE_NAME if settings.secure_cookies else SESSION_COOKIE_NAME


def session_ttl(settings: Settings) -> timedelta:
    return timedelta(days=settings.session_ttl_days)


def session_absolute(settings: Settings) -> timedelta:
    return timedelta(days=settings.session_absolute_days)


def capped_expiry(created_at: datetime, settings: Settings, now: datetime) -> datetime:
    """Sliding expiry from `now`, never beyond the absolute cap from `created_at`."""
    return min(now + session_ttl(settings), created_at + session_absolute(settings))


def set_session_cookie(
    response: Response,
    token: str,
    settings: Settings,
    expires_at: datetime | None = None,
    now: datetime | None = None,
) -> None:
    """Set the session cookie. Max-Age is the full TTL, or the time left until
    `expires_at` when that is sooner (absolute cap)."""
    max_age = int(session_ttl(settings).total_seconds())
    if expires_at is not None:
        max_age = min(max_age, int((expires_at - (now or utcnow())).total_seconds()))
    response.set_cookie(
        session_cookie_name(settings),
        token,
        max_age=max(max_age, 0),
        path=SESSION_COOKIE_PATH,
        secure=settings.secure_cookies,
        httponly=True,
        samesite="lax",
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        session_cookie_name(settings),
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
    db: AsyncSession, token: str, settings: Settings, now: datetime | None = None
) -> ActiveSession | None:
    """Unexpired, unrevoked session within its absolute lifetime whose user is not
    deleted, or None."""
    now = now or utcnow()
    row = (
        await db.execute(
            select(Session, User)
            .join(User, User.id == Session.user_id)
            .where(
                Session.token_hash == hash_token(token),
                Session.revoked_at.is_(None),
                Session.expires_at > now,
                Session.created_at > now - session_absolute(settings),
                User.deleted_at.is_(None),
            )
        )
    ).first()
    if row is None:
        return None
    return ActiveSession(session=row[0], user=row[1])


def needs_refresh(session: Session, settings: Settings, now: datetime) -> bool:
    """Less than half the TTL left AND a refresh would actually move the expiry."""
    if session.expires_at - now >= session_ttl(settings) / 2:
        return False
    return capped_expiry(session.created_at, settings, now) > session.expires_at


async def create_session(db: AsyncSession, user: User, settings: Settings) -> str:
    """Add a brand-new session for `user` and return its raw token (caller commits)."""
    token = generate_token()
    now = utcnow()
    db.add(
        Session(
            user_id=user.id,
            token_hash=hash_token(token),
            created_at=now,
            expires_at=capped_expiry(now, settings, now),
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
    """Find or create the user for `kakao_id`. A nickname from Kakao overwrites the stored
    one; None keeps it. Commits.

    Withdrawn users are never reactivated (I2 option B): withdrawal replaces their
    kakao_id with a tombstone, so a fresh login inserts a NEW user. A legacy row that was
    soft-deleted before tombstoning existed is scrubbed now and a new user is created."""
    for _ in range(2):
        user = await db.scalar(select(User).where(User.kakao_id == kakao_id))
        if user is not None and user.deleted_at is not None:
            await scrub_user(db, user)
            await db.flush()
            user = None
        if user is None:
            user = User(kakao_id=kakao_id, nickname=nickname)
            db.add(user)
        else:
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
    now = utcnow()
    set_session_cookie(response, token, settings, capped_expiry(now, settings, now), now)
    return user
