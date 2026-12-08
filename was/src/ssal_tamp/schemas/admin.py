from typing import Annotated, Literal

from pydantic import AwareDatetime, StringConstraints

from ssal_tamp.schemas.common import ApiModel, StoreRef
from ssal_tamp.schemas.store import QrState, QrTokenStatusValue, Reason

KeyLabel = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]


class AdminStoreResponse(ApiModel):
    store: StoreRef
    role: Literal["owner", "staff"]


class StoreKeyResponse(ApiModel):
    id: str
    label: str
    created_at: AwareDatetime
    revoked_at: AwareDatetime | None
    last_used_at: AwareDatetime | None


class StoreKeyCreateRequest(ApiModel):
    label: KeyLabel


class StoreKeyCreateResponse(ApiModel):
    id: str
    label: str
    key: str


class ManualQrTokenRequest(ApiModel):
    reason: Reason


class Issuer(ApiModel):
    kind: Literal["key", "user"]
    label: str


class IssuanceLogEntry(ApiModel):
    id: str
    state: QrState
    reason: str | None
    issued_by: Issuer
    created_at: AwareDatetime
    status: QrTokenStatusValue
    claimed_at: AwareDatetime | None


class StateCounts(ApiModel):
    auto: int = 0
    manual: int = 0


class StatsResponse(ApiModel):
    days: int
    issued: StateCounts
    claimed: StateCounts
    coupons_issued: int
