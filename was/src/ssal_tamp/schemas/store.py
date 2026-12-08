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

_STATUS_DESC = "`issued` 적립 대기 / `claimed` 적립됨 / `expired` 만료"


class QrTokenCreateRequest(ApiModel):
    type: QrTokenType = Field(
        default="accumulate", description="QR 종류. 현재 `accumulate`(적립)만. 추후 `redeem`"
    )
    # Demo: only 1 stamp per token. The column stays for multi-stamp tokens later.
    count: int = Field(default=1, ge=1, le=1, description="적립 개수. 현재 1만 허용")
    # Required with ?state=manual, refused with ?state=auto (checked in the router).
    reason: Reason | None = Field(
        default=None,
        description="수동 발급 사유 (앞뒤 공백 제거 후 1~200자). "
        "`state=manual`이면 **필수**, `state=auto`이면 **보내면 422**",
        examples=["card terminal down"],
    )


class QrTokenCreateResponse(ApiModel):
    id: str = Field(
        description="발급 기록 id. 상태 조회용이며 QR에 들어가는 토큰과 다르다",
        examples=["0193a1b2-7c4d-7e8f-9a0b-1c2d3e4f5a6b"],
    )
    url: str = Field(
        description="QR로 띄울 주소 `PUBLIC_BASE_URL/c/<token>`. 토큰 원문은 이 응답에서만 나온다",
        examples=["https://example.com/c/Xy3Qk9vT2mN8pL5wR7sA1bC4dE6fG0hJ2kL4mN6pQ8r"],
    )
    expires_at: AwareDatetime = Field(description="만료 시각 (UTC)")
    # Lets the POS countdown run without trusting its own clock.
    ttl_seconds: int = Field(
        description="남은 유효 시간(초). 기기 시계 오차를 피하려면 카운트다운은 "
        "`expires_at` 대신 이 값을 응답 수신 시점부터 센다",
        examples=[300],
    )
    state: QrState = Field(description="`auto` 자동 발급 / `manual` 수동 발급")


class QrTokenStatusResponse(ApiModel):
    id: str = Field(description="발급 기록 id")
    status: QrTokenStatusValue = Field(description=_STATUS_DESC)
    claimed_at: AwareDatetime | None = Field(description="적립 시각. 적립 전이면 `null`")
