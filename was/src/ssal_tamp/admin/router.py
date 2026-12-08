"""/api/admin routes (session auth + owner membership): keys, manual issuance, audit.

Cookie-authenticated, so CsrfOriginMiddleware applies to every POST here.
"""

import re
from datetime import timedelta

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ssal_tamp.admin.deps import OwnedStore, get_owned_store, not_found
from ssal_tamp.auth.deps import get_current_user
from ssal_tamp.core.config import Settings, get_settings
from ssal_tamp.core.db import get_session
from ssal_tamp.core.errors import AppError, ErrorCode
from ssal_tamp.models import Coupon, QrToken, Store, StoreKey, StoreMember, User
from ssal_tamp.models.base import utcnow
from ssal_tamp.models.qr_token import QR_STATE_MANUAL, QR_TYPE_ACCUMULATE
from ssal_tamp.schemas import (
    AdminStoreResponse,
    ErrorResponse,
    IssuanceLogEntry,
    Issuer,
    ManualQrTokenRequest,
    QrTokenCreateResponse,
    QrTokenStatusResponse,
    StateCounts,
    StatsResponse,
    StoreKeyCreateRequest,
    StoreKeyCreateResponse,
    StoreKeyResponse,
    StoreRef,
)
from ssal_tamp.services import qr_tokens
from ssal_tamp.services.store_keys import new_store_key

# Display names when the issuer has none.
OWNER_FALLBACK_LABEL = "점주"
KEY_FALLBACK_LABEL = "기기 키"
_KEY_ID_RE = re.compile(r"[0-9]{1,18}")

router = APIRouter(
    prefix="/api/admin",
    tags=["admin"],
    responses={401: {"model": ErrorResponse}},
)
store_router = APIRouter(
    prefix="/stores/{public_id}",
    responses={404: {"model": ErrorResponse}},
)


@router.get("/stores", response_model=list[AdminStoreResponse])
async def my_stores(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> list[AdminStoreResponse]:
    rows = await db.execute(
        select(Store, StoreMember.role)
        .join(StoreMember, StoreMember.store_id == Store.id)
        .where(StoreMember.user_id == user.id)
        .order_by(Store.id)
    )
    return [
        AdminStoreResponse(store=StoreRef(public_id=store.public_id, name=store.name), role=role)
        for store, role in rows
    ]


@store_router.get("/keys", response_model=list[StoreKeyResponse])
async def list_keys(
    owned: OwnedStore = Depends(get_owned_store),
    db: AsyncSession = Depends(get_session),
) -> list[StoreKeyResponse]:
    keys = await db.scalars(
        select(StoreKey)
        .where(StoreKey.store_id == owned.store.id)
        .order_by(StoreKey.created_at.desc(), StoreKey.id.desc())
    )
    return [
        StoreKeyResponse(
            id=str(key.id),
            label=key.label or "",
            created_at=key.created_at,
            revoked_at=key.revoked_at,
            last_used_at=key.last_used_at,
        )
        for key in keys
    ]


@store_router.post("/keys", status_code=201, response_model=StoreKeyCreateResponse)
async def create_key(
    body: StoreKeyCreateRequest,
    owned: OwnedStore = Depends(get_owned_store),
    db: AsyncSession = Depends(get_session),
) -> StoreKeyCreateResponse:
    key, plaintext = new_store_key(owned.store.id, body.label)
    db.add(key)
    await db.commit()
    return StoreKeyCreateResponse(id=str(key.id), label=body.label, key=plaintext)


@store_router.post("/keys/{key_id}/revoke", status_code=204, response_class=Response)
async def revoke_key(
    key_id: str,
    owned: OwnedStore = Depends(get_owned_store),
    db: AsyncSession = Depends(get_session),
) -> None:
    """Idempotent: revoking again keeps the first `revoked_at`. Key auth reads the row on
    every request, so the key stops working as soon as this commits."""
    if not _KEY_ID_RE.fullmatch(key_id):
        raise not_found()
    mine = and_(StoreKey.id == int(key_id), StoreKey.store_id == owned.store.id)
    if await db.scalar(select(StoreKey.id).where(mine)) is None:
        raise not_found()
    await db.execute(
        update(StoreKey).where(mine, StoreKey.revoked_at.is_(None)).values(revoked_at=utcnow())
    )
    await db.commit()


@store_router.post(
    "/qr-tokens",
    status_code=201,
    response_model=QrTokenCreateResponse,
    responses={429: {"model": ErrorResponse}},
)
async def issue_manual_token(
    body: ManualQrTokenRequest,
    owned: OwnedStore = Depends(get_owned_store),
    db: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> QrTokenCreateResponse:
    issued = await qr_tokens.issue_token(
        db,
        owned.store,
        settings,
        type_=QR_TYPE_ACCUMULATE,
        count=1,
        state=QR_STATE_MANUAL,
        reason=body.reason,
        issued_by_user_id=owned.user.id,
    )
    return qr_tokens.created_response(issued, settings)


@store_router.get("/qr-tokens", response_model=list[IssuanceLogEntry])
async def issuance_log(
    limit: int = Query(default=50, ge=1, le=100),
    before: str | None = Query(default=None, max_length=36),
    owned: OwnedStore = Depends(get_owned_store),
    db: AsyncSession = Depends(get_session),
) -> list[IssuanceLogEntry]:
    """Newest first. `before` is the id of the last entry of the previous page."""
    query = (
        select(QrToken, StoreKey.label, User.nickname)
        .outerjoin(StoreKey, StoreKey.id == QrToken.issued_by_key_id)
        .outerjoin(User, User.id == QrToken.issued_by_user_id)
        .where(QrToken.store_id == owned.store.id)
        .order_by(QrToken.created_at.desc(), QrToken.id.desc())
        .limit(limit)
    )
    if before is not None:
        cursor = await db.scalar(
            select(QrToken.created_at).where(
                QrToken.id == before, QrToken.store_id == owned.store.id
            )
        )
        if cursor is None:
            raise AppError(ErrorCode.VALIDATION_ERROR, 422, "Invalid request: query.before")
        query = query.where(
            or_(
                QrToken.created_at < cursor,
                and_(QrToken.created_at == cursor, QrToken.id < before),
            )
        )
    now = utcnow()
    return [
        IssuanceLogEntry(
            id=token.id,
            state=token.state,
            reason=token.reason,
            issued_by=_issuer(token, key_label, nickname),
            created_at=token.created_at,
            status=qr_tokens.token_status(token, now),
            claimed_at=token.used_at,
        )
        for token, key_label, nickname in await db.execute(query)
    ]


@store_router.get("/qr-tokens/{token_id}", response_model=QrTokenStatusResponse)
async def get_token_status(
    token_id: str,
    owned: OwnedStore = Depends(get_owned_store),
    db: AsyncSession = Depends(get_session),
) -> QrTokenStatusResponse:
    """Polled every 2 s by the owner page after a manual issuance: one row by primary key.
    Another store's id answers like a nonexistent one (404 TOKEN_INVALID)."""
    row = await qr_tokens.get_store_token(db, owned.store, token_id)
    return qr_tokens.status_response(row)


def _issuer(token: QrToken, key_label: str | None, nickname: str | None) -> Issuer:
    if token.issued_by_user_id is not None:
        return Issuer(kind="user", label=nickname or OWNER_FALLBACK_LABEL)
    # Rows from before the audit columns have no issuer; only device keys could issue then.
    return Issuer(kind="key", label=key_label or KEY_FALLBACK_LABEL)


@store_router.get("/stats", response_model=StatsResponse)
async def stats(
    days: int = Query(default=7, ge=1, le=90),
    owned: OwnedStore = Depends(get_owned_store),
    db: AsyncSession = Depends(get_session),
) -> StatsResponse:
    """Rolling window of `days` * 24 h. `claimed` counts the tokens issued in the window
    that have been claimed, so it never exceeds `issued`."""
    since = utcnow() - timedelta(days=days)
    rows = await db.execute(
        select(QrToken.state, func.count(), func.count(QrToken.used_at))
        .where(QrToken.store_id == owned.store.id, QrToken.created_at > since)
        .group_by(QrToken.state)
    )
    issued: dict[str, int] = {}
    claimed: dict[str, int] = {}
    for state, total, used in rows:
        issued[state], claimed[state] = total, used
    coupons = await db.scalar(
        select(func.count())
        .select_from(Coupon)
        .where(Coupon.store_id == owned.store.id, Coupon.issued_at > since)
    )
    return StatsResponse(
        days=days,
        issued=StateCounts(**issued),
        claimed=StateCounts(**claimed),
        coupons_issued=coupons or 0,
    )


router.include_router(store_router)
