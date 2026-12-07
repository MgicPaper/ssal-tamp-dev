from typing import Literal

from ssal_tamp.schemas.common import ApiModel, StoreRef

QrPreviewReason = Literal["TOKEN_INVALID", "TOKEN_EXPIRED", "TOKEN_USED"]


class QrPreviewResponse(ApiModel):
    store: StoreRef | None
    valid: bool
    reason: QrPreviewReason | None


class PromotionResponse(ApiModel):
    store: StoreRef
    promo_text: str
