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


@router.get("/qr/{token}", response_model=QrPreviewResponse)
async def preview_qr(token: str, db: AsyncSession = Depends(get_session)) -> QrPreviewResponse:
    """Store name + validity for the pre-login screen. The store is revealed ONLY for a
    claimable token, so used/expired/unknown tokens leak nothing about the store."""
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


@router.get("/promotions", response_model=list[PromotionResponse])
async def promotions(db: AsyncSession = Depends(get_session)) -> list[PromotionResponse]:
    stores = await db.scalars(select(Store).where(Store.is_promoted.is_(True)).order_by(Store.id))
    return [
        PromotionResponse(
            store=StoreRef(public_id=s.public_id, name=s.name), promo_text=s.promo_text or ""
        )
        for s in stores
    ]
