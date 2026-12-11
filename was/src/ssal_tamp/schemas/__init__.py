"""Pydantic v2 request/response models matching ARCHITECTURE.md 3-1."""

from ssal_tamp.schemas.admin import (
    AdminStoreResponse,
    Claimer,
    IssuanceLogEntry,
    Issuer,
    ManualQrTokenRequest,
    StateCounts,
    StatsResponse,
    StoreKeyCreateRequest,
    StoreKeyCreateResponse,
    StoreKeyResponse,
    StoreSettings,
    StoreSettingsUpdate,
    StoreTransferRequest,
)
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
    QrState,
    QrTokenCreateRequest,
    QrTokenCreateResponse,
    QrTokenStatusResponse,
)

__all__ = [
    "AdminStoreResponse",
    "ClaimRequest",
    "ClaimResponse",
    "Claimer",
    "CouponResponse",
    "ErrorDetail",
    "ErrorResponse",
    "HealthResponse",
    "IssuanceLogEntry",
    "Issuer",
    "ManualQrTokenRequest",
    "MeResponse",
    "PromotionResponse",
    "QrPreviewResponse",
    "QrState",
    "QrTokenCreateRequest",
    "QrTokenCreateResponse",
    "QrTokenStatusResponse",
    "StampCardResponse",
    "StateCounts",
    "StatsResponse",
    "StoreKeyCreateRequest",
    "StoreKeyCreateResponse",
    "StoreKeyResponse",
    "StoreRef",
    "StoreSettings",
    "StoreSettingsUpdate",
    "StoreTransferRequest",
]
