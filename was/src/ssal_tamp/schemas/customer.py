from typing import Literal

from pydantic import AwareDatetime, Field

from ssal_tamp.schemas.common import ApiModel, StoreRef

# secrets.token_urlsafe(32) -> 43 chars of [A-Za-z0-9_-]. Allow some slack, reject junk early.
TOKEN_PATTERN = r"^[A-Za-z0-9_-]{16,128}$"  # noqa: S105


class ClaimRequest(ApiModel):
    token: str = Field(
        pattern=TOKEN_PATTERN,
        description="QR 주소 `/c/<token>`의 `<token>` 부분",
        examples=["Xy3Qk9vT2mN8pL5wR7sA1bC4dE6fG0hJ2kL4mN6pQ8r"],
    )


class ClaimResponse(ApiModel):
    store: StoreRef
    count: int = Field(
        description="적립 후 현재 스탬프 수. 쿠폰이 발급됐으면 **차감한 후** 값 "
        "(목표 3에서 3번째 적립 → `0`)",
        examples=[0],
    )
    goal: int = Field(description="쿠폰 1장에 필요한 스탬프 수", examples=[3])
    coupon_issued: bool = Field(
        description="이번 적립으로 쿠폰이 발급됐는지. 같은 토큰 재요청(멱등)이면 항상 `false`"
    )


class StampCardResponse(ApiModel):
    store: StoreRef
    count: int = Field(description="현재 스탬프 수", examples=[2])
    goal: int = Field(description="쿠폰 1장에 필요한 스탬프 수", examples=[3])
    reward_text: str = Field(description="보상 문구", examples=["아메리카노 1잔"])


class CouponResponse(ApiModel):
    id: str = Field(description="쿠폰 id")
    store: StoreRef
    status: Literal["active", "used", "expired"] = Field(
        description="`active` 사용 가능 / `used` 사용됨 / `expired` 만료"
    )
    issued_at: AwareDatetime = Field(description="발급 시각 (UTC)")
