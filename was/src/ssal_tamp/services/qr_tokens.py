"""QrTokenService: issue one-time tokens (hash stored only), report status, preview."""

import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ssal_tamp.core.config import Settings
from ssal_tamp.core.errors import AppError, ErrorCode
from ssal_tamp.core.security import generate_token, hash_token
from ssal_tamp.models import QrToken, Store
from ssal_tamp.models.base import utcnow
from ssal_tamp.schemas.customer import TOKEN_PATTERN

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


async def issue_token(
    db: AsyncSession, store: Store, settings: Settings, *, type_: str, count: int
) -> IssuedToken:
    """Create a token for `store`. Enforces the per-store hourly issuance cap.
    The plaintext token only ever appears in the returned URL."""
    now = utcnow()
    window_start = now - ISSUE_WINDOW
    recent = select(func.count(), func.min(QrToken.created_at)).where(
        QrToken.store_id == store.id, QrToken.created_at > window_start
    )
    issued, oldest = (await db.execute(recent)).one()
    if issued >= settings.qr_issue_limit_per_hour:
        # A slot frees up when the oldest token in the window ages out.
        wait = (oldest + ISSUE_WINDOW - now).total_seconds() if oldest else ISSUE_WINDOW.seconds
        err = AppError.rate_limited("QR issuance limit reached for this store")
        err.headers = {"Retry-After": str(max(1, math.ceil(wait)))}
        raise err

    plaintext = generate_token()
    row = QrToken(
        token_hash=hash_token(plaintext),
        store_id=store.id,
        type=type_,
        count=count,
        expires_at=now + timedelta(seconds=settings.qr_token_ttl_seconds),
        created_at=now,
    )
    db.add(row)
    await db.commit()
    url = f"{settings.public_base_url.rstrip('/')}/c/{plaintext}"
    return IssuedToken(row=row, url=url)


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
