"""/api/store routes (store-key auth): issue one-time QR tokens and poll their status."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ssal_tamp.core.config import Settings, get_settings
from ssal_tamp.core.db import get_session
from ssal_tamp.models import Store
from ssal_tamp.models.base import utcnow
from ssal_tamp.schemas import (
    ErrorResponse,
    QrTokenCreateRequest,
    QrTokenCreateResponse,
    QrTokenStatusResponse,
)
from ssal_tamp.services import qr_tokens
from ssal_tamp.store.deps import get_current_store

router = APIRouter(
    prefix="/api/store",
    tags=["store"],
    responses={401: {"model": ErrorResponse}},
)


@router.post(
    "/qr-tokens",
    status_code=201,
    response_model=QrTokenCreateResponse,
    responses={429: {"model": ErrorResponse}},
)
async def create_qr_token(
    body: QrTokenCreateRequest,
    store: Store = Depends(get_current_store),
    db: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> QrTokenCreateResponse:
    issued = await qr_tokens.issue_token(db, store, settings, type_=body.type, count=body.count)
    return QrTokenCreateResponse(
        id=issued.row.id,
        url=issued.url,
        expires_at=issued.row.expires_at,
        ttl_seconds=settings.qr_token_ttl_seconds,
    )


@router.get(
    "/qr-tokens/{token_id}",
    response_model=QrTokenStatusResponse,
    responses={404: {"model": ErrorResponse}},
)
async def get_qr_token_status(
    token_id: str,
    store: Store = Depends(get_current_store),
    db: AsyncSession = Depends(get_session),
) -> QrTokenStatusResponse:
    row = await qr_tokens.get_store_token(db, store, token_id)
    return QrTokenStatusResponse(
        id=row.id,
        status=qr_tokens.token_status(row, utcnow()),
        claimed_at=row.used_at,
    )
