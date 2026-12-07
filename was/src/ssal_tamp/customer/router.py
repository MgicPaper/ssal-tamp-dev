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

_AUTH_ERRORS = {401: {"model": ErrorResponse}}

stamps_router = APIRouter(prefix="/api/stamps", tags=["stamps"], responses=_AUTH_ERRORS)
me_router = APIRouter(prefix="/api/me", tags=["me"], responses=_AUTH_ERRORS)


@stamps_router.post(
    "/claim",
    response_model=ClaimResponse,
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        410: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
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


@me_router.get("/stamp-cards", response_model=list[StampCardResponse])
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


@me_router.get("/coupons", response_model=list[CouponResponse])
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
