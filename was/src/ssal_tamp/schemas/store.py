from typing import Literal

from pydantic import AwareDatetime, Field

from ssal_tamp.schemas.common import ApiModel

QrTokenType = Literal["accumulate"]  # "redeem" later
QrTokenStatusValue = Literal["issued", "claimed", "expired"]


class QrTokenCreateRequest(ApiModel):
    type: QrTokenType = "accumulate"
    # Demo: only 1 stamp per token. The column stays for multi-stamp tokens later.
    count: int = Field(default=1, ge=1, le=1)


class QrTokenCreateResponse(ApiModel):
    id: str
    url: str
    expires_at: AwareDatetime
    # Lets the POS countdown run without trusting its own clock.
    ttl_seconds: int


class QrTokenStatusResponse(ApiModel):
    id: str
    status: QrTokenStatusValue
    claimed_at: AwareDatetime | None
