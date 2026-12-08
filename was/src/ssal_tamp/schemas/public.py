from typing import Literal

from pydantic import Field

from ssal_tamp.schemas.common import ApiModel, StoreRef

QrPreviewReason = Literal["TOKEN_INVALID", "TOKEN_EXPIRED", "TOKEN_USED"]


class QrPreviewResponse(ApiModel):
    store: StoreRef | None = Field(
        description="적립 가능한 토큰일 때만 매장 정보. 아니면 `null` "
        "(쓰인/만료 토큰으로 매장 노출 방지)"
    )
    valid: bool = Field(description="지금 적립 가능한지")
    reason: QrPreviewReason | None = Field(
        description="`valid=false`인 이유: `TOKEN_INVALID` 없음 / `TOKEN_EXPIRED` 만료 / "
        "`TOKEN_USED` 사용됨. 유효하면 `null`"
    )


class PromotionResponse(ApiModel):
    store: StoreRef
    promo_text: str = Field(description="행사 문구", examples=["이번 주 2배 적립"])
