"""Customer routes: /api/stamps (claim) and /api/me (stamp cards, coupons)."""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ssal_tamp.auth.deps import get_current_user
from ssal_tamp.core.db import get_session
from ssal_tamp.models import Coupon, StampCard, Store, User
from ssal_tamp.models.base import utcnow
from ssal_tamp.schemas import (
    ClaimRequest,
    ClaimResponse,
    CouponResponse,
    ErrorResponse,
    StampCardResponse,
    StoreRef,
)
from ssal_tamp.services import stamps

_AUTH_ERRORS = {401: {"model": ErrorResponse, "description": "`UNAUTHORIZED`: 로그인 필요"}}

stamps_router = APIRouter(prefix="/api/stamps", tags=["stamps"], responses=_AUTH_ERRORS)
me_router = APIRouter(prefix="/api/me", tags=["me"], responses=_AUTH_ERRORS)


@stamps_router.post(
    "/claim",
    response_model=ClaimResponse,
    summary="QR로 적립",
    description="""QR 토큰을 소비하고 스탬프 1개를 적립한다.
`/c/:token` 화면이 로그인 확인 후 호출한다.

- 비로그인이면 `401` → 카카오 로그인(`next=/c/<token>`)으로 보낸 뒤 다시 호출한다.
- 목표 개수에 도달하면 쿠폰이 발급되고 `count`는 차감된 값이 된다.
- **멱등:** 내가 이미 쓴 토큰을 다시 보내면 재적립 없이 `200`과 현재 카드 상태
  (`coupon_issued: false`). 새로고침·중복 탭에 안전하다.
- `COOLDOWN`이면 토큰은 소비되지 않는다. `Retry-After` 뒤 같은 QR로 재시도 가능 (만료 전까지).""",
    response_description="적립 후 카드 상태",
    responses={
        404: {"model": ErrorResponse, "description": "`TOKEN_INVALID`: 없는 토큰"},
        409: {"model": ErrorResponse, "description": "`TOKEN_USED`: 다른 사람이 이미 사용"},
        410: {"model": ErrorResponse, "description": "`TOKEN_EXPIRED`: 만료. 점원에게 새 QR 요청"},
        429: {
            "model": ErrorResponse,
            "description": "`COOLDOWN`: 같은 매장 재적립 대기 (`Retry-After` 헤더, 초)",
        },
    },
)
async def claim_stamp(
    body: ClaimRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ClaimResponse:
    result = await stamps.claim(db, user, body.token)
    return ClaimResponse(
        store=StoreRef(public_id=result.store_public_id, name=result.store_name),
        count=result.count,
        goal=result.goal,
        coupon_issued=result.coupon_issued,
    )


@me_router.get(
    "/stamp-cards",
    response_model=list[StampCardResponse],
    summary="내 스탬프 카드",
    description="매장별 스탬프 현황. 최근 적립한 매장부터.",
)
async def my_stamp_cards(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> list[StampCardResponse]:
    rows = await db.execute(
        select(StampCard, Store)
        .join(Store, Store.id == StampCard.store_id)
        .where(StampCard.user_id == user.id)
        .order_by(StampCard.updated_at.desc(), Store.id)
    )
    return [
        StampCardResponse(
            store=StoreRef(public_id=store.public_id, name=store.name),
            count=card.count,
            goal=store.stamp_goal,
            reward_text=store.reward_text,
        )
        for card, store in rows
    ]


@me_router.get(
    "/coupons",
    response_model=list[CouponResponse],
    summary="내 쿠폰",
    description="보유 쿠폰. 최신 발급 순. 쿠폰 사용 처리 API는 아직 없다.",
)
async def my_coupons(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> list[CouponResponse]:
    rows = await db.execute(
        select(Coupon, Store)
        .join(Store, Store.id == Coupon.store_id)
        .where(Coupon.user_id == user.id)
        .order_by(Coupon.issued_at.desc(), Coupon.id.desc())
    )
    now = utcnow()
    return [
        CouponResponse(
            id=coupon.id,
            store=StoreRef(public_id=store.public_id, name=store.name),
            status=stamps.coupon_status(coupon, now),
            issued_at=coupon.issued_at,
        )
        for coupon, store in rows
    ]
