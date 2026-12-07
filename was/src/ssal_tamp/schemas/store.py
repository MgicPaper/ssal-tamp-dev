from typing import Literal

from pydantic import AwareDatetime, Field

from ssal_tamp.schemas.common import ApiModel

QrTokenType = Literal["accumulate"]  # "redeem" later
QrTokenStatusValue = Literal["issued", "claimed", "expired"]


class QrTokenCreateRequest(ApiModel):
    type: QrTokenType = "accumulate"
    # Upper bound is a guess for the demo; caps damage from a leaked store key.
    count: int = Field(default=1, ge=1, le=10)


class QrTokenCreateResponse(ApiModel):
    id: str
    url: str
    expires_at: AwareDatetime


class QrTokenStatusResponse(ApiModel):
    id: str
    status: QrTokenStatusValue
    claimed_at: AwareDatetime | None
