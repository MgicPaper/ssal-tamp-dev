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
    Claimer,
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
    StoreSettings,
    StoreSettingsUpdate,
    StoreTransferRequest,
)
from ssal_tamp.services import claim_audit, members, qr_tokens
from ssal_tamp.services.store_keys import new_store_key

# Display names when the issuer has none.
OWNER_FALLBACK_LABEL = "점주"
KEY_FALLBACK_LABEL = "기기 키"
_KEY_ID_RE = re.compile(r"[0-9]{1,18}")

router = APIRouter(
    prefix="/api/admin",
    tags=["admin"],
    responses={401: {"model": ErrorResponse, "description": "`UNAUTHORIZED`: 로그인 필요"}},
)
store_router = APIRouter(
    prefix="/stores/{public_id}",
    responses={
        404: {
            "model": ErrorResponse,
            "description": "`NOT_FOUND`: 없는 매장이거나 내가 owner가 아닌 매장 (구분하지 않음)",
        }
    },
)


@router.get(
    "/stores",
    response_model=list[AdminStoreResponse],
    summary="내 매장 목록",
    description="내가 멤버인 매장. 점주로 등록되지 않았으면 `[]`. 이후 API의 `{public_id}`는 "
    "여기서 얻는다.",
)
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


@store_router.get(
    "/keys",
    response_model=list[StoreKeyResponse],
    summary="기기 키 목록",
    description="폐기된 키를 포함한 전체 목록, 최신 발급 순. 키 원문은 절대 나오지 않는다.",
)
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


@store_router.post(
    "/keys",
    status_code=201,
    response_model=StoreKeyCreateResponse,
    summary="기기 키 발급",
    description="매장 기기(POS·태블릿)용 키를 발급한다. 응답의 `key`는 **이번 한 번만** 나오므로 "
    "바로 기기에 설정한다. 잃어버리면 폐기 후 새로 발급한다.",
)
async def create_key(
    body: StoreKeyCreateRequest,
    owned: OwnedStore = Depends(get_owned_store),
    db: AsyncSession = Depends(get_session),
) -> StoreKeyCreateResponse:
    key, plaintext = new_store_key(owned.store.id, body.label)
    db.add(key)
    await db.commit()
    return StoreKeyCreateResponse(id=str(key.id), label=body.label, key=plaintext)


@store_router.post(
    "/keys/{key_id}/revoke",
    status_code=204,
    response_class=Response,
    summary="기기 키 폐기",
    description="즉시 효력: 다음 요청부터 그 키는 `401 STORE_KEY_INVALID`. 멱등이라 다시 호출해도 "
    "`204`이며 처음 폐기 시각이 유지된다. 다른 매장의 키 id나 없는 id는 `404 NOT_FOUND`.",
)
async def revoke_key(
    key_id: str,
    owned: OwnedStore = Depends(get_owned_store),
    db: AsyncSession = Depends(get_session),
) -> None:
    # Idempotent: revoking again keeps the first `revoked_at`. Key auth reads the row on
    # every request, so the key stops working as soon as this commits.
    if not _KEY_ID_RE.fullmatch(key_id):
        raise not_found()
    mine = and_(StoreKey.id == int(key_id), StoreKey.store_id == owned.store.id)
    if await db.scalar(select(StoreKey.id).where(mine)) is None:
        raise not_found()
    await db.execute(
        update(StoreKey).where(mine, StoreKey.revoked_at.is_(None)).values(revoked_at=utcnow())
    )
    await db.commit()


@store_router.get(
    "/settings",
    response_model=StoreSettings,
    summary="매장 설정 조회",
)
async def get_store_settings(owned: OwnedStore = Depends(get_owned_store)) -> StoreSettings:
    return StoreSettings.model_validate(owned.store)


@store_router.patch(
    "/settings",
    response_model=StoreSettings,
    summary="매장 설정 변경",
    description="""매장 이름, 목표 개수, 쿨타임, 수동 발급 허용 중 **보낸 항목만** 바꾸고 전체 설정을 돌려준다. 즉시 적용되며 멱등이다.

- `stamp_goal`: 손님이 모은 스탬프는 그대로다. 목표를 낮춰 이미 채운 손님은 **다음 적립 때** 쿠폰을 받는다.
- `cooldown_sec`: 이미 대기 중인 손님에게도 새 값이 적용된다.
- `manual_issue_enabled`: 끄면 이 응답 이후로 수동 QR이 발급되지 않는다. 이미 발급된 QR은 만료(기본 5분)될 때까지 적립할 수 있다.""",  # noqa: E501
)
async def update_store_settings(
    body: StoreSettingsUpdate,
    owned: OwnedStore = Depends(get_owned_store),
    db: AsyncSession = Depends(get_session),
) -> StoreSettings:
    store = owned.store
    await db.execute(
        update(Store).where(Store.id == store.id).values(**body.model_dump(exclude_unset=True))
    )
    await db.commit()
    await db.refresh(store)
    return StoreSettings.model_validate(store)


@store_router.post(
    "/transfer",
    status_code=204,
    response_class=Response,
    summary="점주 변경",
    description="내 점주 권한을 다른 회원에게 넘긴다. **즉시 이 매장에 접근할 수 없게 되고**, "
    "되돌리려면 새 점주가 다시 넘겨줘야 한다. 다른 공동 점주와 기기 키는 그대로이므로 "
    "새 점주는 기기 키를 새로 발급하는 것이 안전하다. 자기 자신에게 넘기면 422.",
    responses={
        404: {
            "model": ErrorResponse,
            "description": "`USER_NOT_FOUND`: 없는 회원이거나 탈퇴한 회원 / "
            "`NOT_FOUND`: 없는 매장이거나 내가 owner가 아닌 매장",
        }
    },
)
async def transfer_store(
    body: StoreTransferRequest,
    owned: OwnedStore = Depends(get_owned_store),
    db: AsyncSession = Depends(get_session),
) -> None:
    await members.transfer_ownership(db, owned.store.id, owned.user.id, body.new_owner_id)


@store_router.post(
    "/qr-tokens",
    status_code=201,
    response_model=QrTokenCreateResponse,
    summary="수동 QR 발급 (점주)",
    description="결제기 장애 등으로 점주가 직접 QR을 발급한다. 응답은 기기 발급과 같고 항상 "
    '`state: "manual"`, 발급자는 로그인한 점주로 기록된다. 적립 여부는 '
    "`GET .../qr-tokens/{token_id}`로 폴링한다.",
    responses={
        403: {
            "model": ErrorResponse,
            "description": "`MANUAL_DISABLED`: 수동 발급을 꺼 둔 매장",
        },
        429: {
            "model": ErrorResponse,
            "description": "`RATE_LIMITED`: 기기 발급과 공유하는 매장당 시간당 상한 초과",
        },
    },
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


@store_router.get(
    "/qr-tokens",
    response_model=list[IssuanceLogEntry],
    summary="QR 발급 기록",
    description="자동·수동 발급 전체 기록, 최신 순. "
    "발급 주체·사유·적립 여부와 적립한 손님의 익명 번호를 감사용으로 확인한다. 같은 손님이 "
    "수동 적립을 7일 안에 3번 이상 받으면 `claimed_by.repeat_warning`이 `true`다.",
)
async def issuance_log(
    limit: int = Query(default=50, ge=1, le=100, description="한 번에 가져올 개수 (1~100)"),
    before: str | None = Query(
        default=None,
        max_length=36,
        description="다음 페이지: 이전 응답 마지막 항목의 `id`. 이 매장에 없는 id면 422",
    ),
    owned: OwnedStore = Depends(get_owned_store),
    db: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> list[IssuanceLogEntry]:
    # Newest first. `before` is the id of the last entry of the previous page.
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
    rows = (await db.execute(query)).all()
    manual_counts = await claim_audit.manual_claim_counts(db, owned.store, [r[0] for r in rows])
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
            claimed_by=_claimer(token, owned.store, settings, manual_counts),
        )
        for token, key_label, nickname in rows
    ]


@store_router.get(
    "/qr-tokens/{token_id}",
    response_model=QrTokenStatusResponse,
    summary="QR 적립 여부 조회 (점주)",
    description="수동 발급 후 점주 화면이 2초 간격으로 폴링한다. 다른 매장의 id나 없는 id는 "
    "`404 TOKEN_INVALID`.",
)
async def get_token_status(
    token_id: str,
    owned: OwnedStore = Depends(get_owned_store),
    db: AsyncSession = Depends(get_session),
) -> QrTokenStatusResponse:
    # One row by primary key; another store's id answers like a nonexistent one.
    row = await qr_tokens.get_store_token(db, owned.store, token_id)
    return qr_tokens.status_response(row)


def _issuer(token: QrToken, key_label: str | None, nickname: str | None) -> Issuer:
    if token.issued_by_user_id is not None:
        return Issuer(kind="user", label=nickname or OWNER_FALLBACK_LABEL)
    # Rows from before the audit columns have no issuer; only device keys could issue then.
    return Issuer(kind="key", label=key_label or KEY_FALLBACK_LABEL)


def _claimer(
    token: QrToken, store: Store, settings: Settings, manual_counts: dict[str, int]
) -> Claimer | None:
    if token.id not in manual_counts:  # not claimed
        return None
    count = manual_counts[token.id]
    return Claimer(
        code=claim_audit.customer_code(settings, store, token.used_by),
        manual_claims_7d=count,
        repeat_warning=token.state == QR_STATE_MANUAL and count >= claim_audit.REPEAT_WARN_AT,
    )


@store_router.get(
    "/stats",
    response_model=StatsResponse,
    summary="발급·적립 통계",
    description="최근 `days` * 24시간 동안의 자동/수동 발급 수, 그중 적립된 수, 쿠폰 발급 수.",
)
async def stats(
    days: int = Query(default=7, ge=1, le=90, description="집계 기간 (1~90일)"),
    owned: OwnedStore = Depends(get_owned_store),
    db: AsyncSession = Depends(get_session),
) -> StatsResponse:
    # Rolling window of `days` * 24 h. `claimed` counts the tokens issued in the window
    # that have been claimed, so it never exceeds `issued`.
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
