from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, StringConstraints

from ssal_tamp.models.qr_token import REASON_MAX_LEN
from ssal_tamp.schemas.common import ApiModel

QrTokenType = Literal["accumulate"]  # "redeem" later
QrTokenStatusValue = Literal["issued", "claimed", "expired"]
QrState = Literal["auto", "manual"]
# Trimmed first, then 1..200 characters.
Reason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=REASON_MAX_LEN)
]


class QrTokenCreateRequest(ApiModel):
    type: QrTokenType = "accumulate"
    # Demo: only 1 stamp per token. The column stays for multi-stamp tokens later.
    count: int = Field(default=1, ge=1, le=1)
    # Required with ?state=manual, refused with ?state=auto (checked in the router).
    reason: Reason | None = None


class QrTokenCreateResponse(ApiModel):
    id: str
    url: str
    expires_at: AwareDatetime
    # Lets the POS countdown run without trusting its own clock.
    ttl_seconds: int
    state: QrState


class QrTokenStatusResponse(ApiModel):
    id: str
    status: QrTokenStatusValue
    claimed_at: AwareDatetime | None
