"""/api/public routes (no auth): QR preview and promoted stores."""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ssal_tamp.core.db import get_session
from ssal_tamp.core.errors import ErrorCode
from ssal_tamp.models import Store
from ssal_tamp.models.base import utcnow
from ssal_tamp.schemas import PromotionResponse, QrPreviewResponse, StoreRef
from ssal_tamp.services import qr_tokens

router = APIRouter(prefix="/api/public", tags=["public"])


@router.get(
    "/qr/{token}",
    response_model=QrPreviewResponse,
    summary="QR 미리보기",
    description="""로그인 전 화면에 "OO카페 스탬프 적립" 문구를 보여주기 위해 호출한다.
토큰을 **소비하지 않는다**.

- 결과와 상관없이 항상 `200`. 유효 여부는 본문의 `valid`, `reason`으로 판단한다.
- 적립 가능한 토큰일 때만 `store`를 준다.""",
)
async def preview_qr(token: str, db: AsyncSession = Depends(get_session)) -> QrPreviewResponse:
    # The store is revealed ONLY for a claimable token, so used/expired/unknown tokens
    # leak nothing about the store.
    found = await qr_tokens.find_by_plaintext(db, token)
    if found is None:
        return QrPreviewResponse(store=None, valid=False, reason=ErrorCode.TOKEN_INVALID)
    row, store = found
    reason = qr_tokens.token_state(row, utcnow())
    if reason is not None:
        return QrPreviewResponse(store=None, valid=False, reason=reason)
    return QrPreviewResponse(
        store=StoreRef(public_id=store.public_id, name=store.name), valid=True, reason=None
    )


@router.get(
    "/promotions",
    response_model=list[PromotionResponse],
    summary="행사 매장 목록",
    description="홈 화면에 노출할 행사(광고) 매장. 운영자가 지정한 매장만, 등록 순.",
)
async def promotions(db: AsyncSession = Depends(get_session)) -> list[PromotionResponse]:
    stores = await db.scalars(select(Store).where(Store.is_promoted.is_(True)).order_by(Store.id))
    return [
        PromotionResponse(
            store=StoreRef(public_id=s.public_id, name=s.name), promo_text=s.promo_text or ""
        )
        for s in stores
    ]
