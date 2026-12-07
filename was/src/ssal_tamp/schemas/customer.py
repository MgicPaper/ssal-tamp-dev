from typing import Literal

from pydantic import AwareDatetime, Field

from ssal_tamp.schemas.common import ApiModel, StoreRef

# secrets.token_urlsafe(32) -> 43 chars of [A-Za-z0-9_-]. Allow some slack, reject junk early.
TOKEN_PATTERN = r"^[A-Za-z0-9_-]{16,128}$"  # noqa: S105


class ClaimRequest(ApiModel):
    token: str = Field(pattern=TOKEN_PATTERN)


class ClaimResponse(ApiModel):
    store: StoreRef
    count: int
    goal: int
    coupon_issued: bool


class StampCardResponse(ApiModel):
    store: StoreRef
    count: int
    goal: int
    reward_text: str


class CouponResponse(ApiModel):
    id: str
    store: StoreRef
    status: Literal["active", "used", "expired"]
    issued_at: AwareDatetime
