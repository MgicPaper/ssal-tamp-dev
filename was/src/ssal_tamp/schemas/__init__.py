"""Pydantic v2 request/response models matching ARCHITECTURE.md 3-1."""

from ssal_tamp.schemas.auth import MeResponse
from ssal_tamp.schemas.common import (
    ErrorDetail,
    ErrorResponse,
    HealthResponse,
    StoreRef,
)
from ssal_tamp.schemas.customer import (
    ClaimRequest,
    ClaimResponse,
    CouponResponse,
    StampCardResponse,
)
from ssal_tamp.schemas.public import PromotionResponse, QrPreviewResponse
from ssal_tamp.schemas.store import (
    QrTokenCreateRequest,
    QrTokenCreateResponse,
    QrTokenStatusResponse,
)

__all__ = [
    "ClaimRequest",
    "ClaimResponse",
    "CouponResponse",
    "ErrorDetail",
    "ErrorResponse",
    "HealthResponse",
    "MeResponse",
    "PromotionResponse",
    "QrPreviewResponse",
    "QrTokenCreateRequest",
    "QrTokenCreateResponse",
    "QrTokenStatusResponse",
    "StampCardResponse",
    "StoreRef",
]
