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
    responses={
        401: {"model": ErrorResponse, "description": "`STORE_KEY_INVALID`: 기기 키 없음·무효·폐기"}
    },
)


@router.post(
    "/qr-tokens",
    status_code=201,
    response_model=QrTokenCreateResponse,
    summary="일회용 QR 발급",
    description="""결제 1건마다 호출해 일회용 QR을 발급한다. 응답의 `url`을 QR 코드로 화면에 띄운다.

- 토큰은 **한 번만** 적립에 쓸 수 있고 기본 5분 뒤 만료된다.
- 발급 기록에 `state`, `reason`, 발급 시각, 발급한 기기 키가 남는다.
- 매장당 시간당 발급 상한(기본 120개)을 넘으면 `429 RATE_LIMITED`.
- 적립 여부는 `GET /api/store/qr-tokens/{id}`로 폴링한다.""",
    response_description="발급된 QR",
    responses={
        403: {
            "model": ErrorResponse,
            "description": "`MANUAL_DISABLED`: 점주가 수동 발급을 꺼 둠 (`state=manual`만 해당)",
        },
        422: {
            "model": ErrorResponse,
            "description": "`state` 없음/잘못됨, `manual`인데 `reason` 없음, "
            "`auto`인데 `reason` 있음",
        },
        429: {
            "model": ErrorResponse,
            "description": "`RATE_LIMITED`: 매장당 시간당 발급 상한 초과 (`Retry-After` 헤더)",
        },
    },
)
async def create_qr_token(
    body: QrTokenCreateRequest,
    state: QrState = Query(
        description="**필수.** `auto` 결제 흐름에서 자동 발급 / "
        "`manual` 직원이 수동 발급 (`reason` 필수)"
    ),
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
    summary="QR 적립 여부 조회",
    description="발급한 QR이 적립됐는지 확인한다. 기기 화면이 2초 간격 정도로 폴링해 "
    '`claimed`가 되면 "적립 완료"를 띄운다. `token_id`는 발급 응답의 `id`.',
    responses={
        404: {
            "model": ErrorResponse,
            "description": "`TOKEN_INVALID`: 없는 id 또는 다른 매장의 id (구분하지 않음)",
        }
    },
)
async def get_qr_token_status(
    token_id: str,
    store: Store = Depends(get_current_store),
    db: AsyncSession = Depends(get_session),
) -> QrTokenStatusResponse:
    row = await qr_tokens.get_store_token(db, store, token_id)
    return qr_tokens.status_response(row)
