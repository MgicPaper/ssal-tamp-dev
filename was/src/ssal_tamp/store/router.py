"""/api/store routes (store-key auth): issue one-time QR tokens and poll their status."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ssal_tamp.core.config import Settings, get_settings
from ssal_tamp.core.db import get_session
from ssal_tamp.core.errors import AppError, ErrorCode
from ssal_tamp.models import Store
from ssal_tamp.models.qr_token import QR_STATE_MANUAL
from ssal_tamp.schemas import (
    ErrorResponse,
    QrState,
    QrTokenCreateRequest,
    QrTokenCreateResponse,
    QrTokenStatusResponse,
)
from ssal_tamp.services import qr_tokens
from ssal_tamp.store.deps import StoreKeyAuth, get_current_store, get_store_key_auth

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
    state: QrState = Query(),
    auth: StoreKeyAuth = Depends(get_store_key_auth),
    db: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> QrTokenCreateResponse:
    # A manual issuance must say why; an automatic one must not claim a reason.
    if (state == QR_STATE_MANUAL) != (body.reason is not None):
        raise AppError(ErrorCode.VALIDATION_ERROR, 422, "Invalid request: body.reason")
    issued = await qr_tokens.issue_token(
        db,
        auth.store,
        settings,
        type_=body.type,
        count=body.count,
        state=state,
        reason=body.reason,
        issued_by_key_id=auth.key_id,
    )
    return qr_tokens.created_response(issued, settings)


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
    return qr_tokens.status_response(row)
