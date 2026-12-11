"""QrTokenService: issue one-time tokens (hash stored only), report status, preview."""

import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ssal_tamp.core.config import Settings
from ssal_tamp.core.errors import AppError, ErrorCode
from ssal_tamp.core.security import generate_token, hash_token
from ssal_tamp.models import QrToken, Store
from ssal_tamp.models.base import utcnow
from ssal_tamp.models.qr_token import QR_STATE_MANUAL
from ssal_tamp.schemas.customer import TOKEN_PATTERN
from ssal_tamp.schemas.store import QrTokenCreateResponse, QrTokenStatusResponse

_TOKEN_RE = re.compile(TOKEN_PATTERN)

ISSUE_WINDOW = timedelta(hours=1)

STATUS_ISSUED = "issued"
STATUS_CLAIMED = "claimed"
STATUS_EXPIRED = "expired"


@dataclass(frozen=True)
class IssuedToken:
    row: QrToken
    url: str


def is_well_formed(token: str) -> bool:
    return _TOKEN_RE.fullmatch(token) is not None


def token_state(token: QrToken, now: datetime) -> str | None:
    """Return None if claimable, else the error code that explains why not.
    A used token reports TOKEN_USED even after it has also expired."""
    if token.used_at is not None:
        return ErrorCode.TOKEN_USED
    if token.expires_at <= now:
        return ErrorCode.TOKEN_EXPIRED
    return None


def token_status(token: QrToken, now: datetime) -> str:
    if token.used_at is not None:
        return STATUS_CLAIMED
    if token.expires_at <= now:
        return STATUS_EXPIRED
    return STATUS_ISSUED


async def lock_store_for_issuance(db: AsyncSession, store_id: int) -> None:
    """Serialize issuance per store until commit/rollback, so COUNT + INSERT is atomic.

    MySQL: `SELECT ... FOR UPDATE` takes an X lock on the store row; a concurrent issuer
    for the same store waits here, and its COUNT (first consistent read of its fresh
    transaction, taken after the lock is granted) sees our committed token.
    SQLite (tests/dev) ignores FOR UPDATE, so take its database write lock instead with
    a no-op UPDATE; writers then serialize the same way.
    """
    if db.get_bind().dialect.name == "sqlite":
        await db.execute(update(Store).where(Store.id == store_id).values(id=Store.id))
    else:
        await db.execute(select(Store.id).where(Store.id == store_id).with_for_update())


async def count_recent(
    db: AsyncSession, store_id: int, now: datetime
) -> tuple[int, datetime | None]:
    """Tokens issued by the store in the rolling window, and the oldest one's time."""
    recent = select(func.count(), func.min(QrToken.created_at)).where(
        QrToken.store_id == store_id, QrToken.created_at > now - ISSUE_WINDOW
    )
    issued, oldest = (await db.execute(recent)).one()
    return issued, oldest


async def issue_token(
    db: AsyncSession,
    store: Store,
    settings: Settings,
    *,
    type_: str,
    count: int,
    state: str,
    reason: str | None = None,
    issued_by_key_id: int | None = None,
    issued_by_user_id: str | None = None,
) -> IssuedToken:
    """Create a token for `store`. Every issuance path goes through here, so they share
    one cap and the owner's manual switch, and all leave an audit record. Enforces the
    per-store hourly issuance cap atomically (per-store lock around COUNT + INSERT).
    Commits. The plaintext token only ever appears in the returned URL."""
    store_id = store.id
    # End the transaction the store-key lookup opened: under MySQL REPEATABLE READ its
    # snapshot predates any lock we take below, so a plain COUNT in it would miss tokens
    # committed by a concurrent issuer while we waited. (expire_on_commit=False keeps
    # `store` usable.)
    await db.commit()
    await lock_store_for_issuance(db, store_id)
    # Read under the lock, not from `store`: switching manual issuance off waits for the
    # same row, so once that request returns no further manual QR can appear.
    if state == QR_STATE_MANUAL and not await db.scalar(
        select(Store.manual_issue_enabled).where(Store.id == store_id)
    ):
        await db.rollback()  # release the store lock
        raise AppError.manual_disabled()
    now = utcnow()
    issued, oldest = await count_recent(db, store_id, now)
    if issued >= settings.qr_issue_limit_per_hour:
        await db.rollback()  # release the store lock
        # A slot frees up when the oldest token in the window ages out.
        wait = (oldest + ISSUE_WINDOW - now).total_seconds() if oldest else ISSUE_WINDOW.seconds
        err = AppError.rate_limited("QR issuance limit reached for this store")
        err.headers = {"Retry-After": str(max(1, math.ceil(wait)))}
        raise err

    plaintext = generate_token()
    row = QrToken(
        token_hash=hash_token(plaintext),
        store_id=store_id,
        type=type_,
        count=count,
        expires_at=now + timedelta(seconds=settings.qr_token_ttl_seconds),
        created_at=now,
        state=state,
        reason=reason,
        issued_by_key_id=issued_by_key_id,
        issued_by_user_id=issued_by_user_id,
    )
    db.add(row)
    await db.commit()
    url = f"{settings.public_base_url.rstrip('/')}/c/{plaintext}"
    return IssuedToken(row=row, url=url)


def created_response(issued: IssuedToken, settings: Settings) -> QrTokenCreateResponse:
    return QrTokenCreateResponse(
        id=issued.row.id,
        url=issued.url,
        expires_at=issued.row.expires_at,
        ttl_seconds=settings.qr_token_ttl_seconds,
        state=issued.row.state,
    )


def status_response(token: QrToken) -> QrTokenStatusResponse:
    return QrTokenStatusResponse(
        id=token.id, status=token_status(token, utcnow()), claimed_at=token.used_at
    )


async def get_store_token(db: AsyncSession, store: Store, token_id: str) -> QrToken:
    """Look up a token by id, scoped to `store`. Another store's id is
    indistinguishable from a nonexistent one (TOKEN_INVALID)."""
    row = await db.scalar(
        select(QrToken).where(QrToken.id == token_id, QrToken.store_id == store.id)
    )
    if row is None:
        raise AppError.token_invalid()
    return row


async def load_by_hash(db: AsyncSession, token_hash: str) -> tuple[QrToken, Store] | None:
    """Non-locking read of a token and its store."""
    row = (
        await db.execute(
            select(QrToken, Store)
            .join(Store, Store.id == QrToken.store_id)
            .where(QrToken.token_hash == token_hash)
        )
    ).first()
    return None if row is None else (row[0], row[1])


async def find_by_plaintext(db: AsyncSession, token: str) -> tuple[QrToken, Store] | None:
    if not is_well_formed(token):
        return None
    return await load_by_hash(db, hash_token(token))
