from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    Field,
    StrictBool,
    StrictInt,
    StringConstraints,
    model_validator,
)

from ssal_tamp.models.base import PUBLIC_ID_LEN
from ssal_tamp.models.store import COOLDOWN_SEC_MAX, STAMP_GOAL_MAX, STORE_NAME_MAX
from ssal_tamp.schemas.common import ApiModel, StoreRef
from ssal_tamp.schemas.store import QrState, QrTokenStatusValue, Reason

KeyLabel = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]


class AdminStoreResponse(ApiModel):
    store: StoreRef
    role: Literal["owner", "staff"] = Field(
        description="`owner` 점주 / `staff` 직원 (정의만 있고 아직 권한 없음)"
    )


class StoreKeyResponse(ApiModel):
    id: str = Field(description="기기 키 id (폐기할 때 사용)", examples=["3"])
    label: str = Field(description="키 이름", examples=["Counter POS"])
    created_at: AwareDatetime = Field(description="발급 시각")
    revoked_at: AwareDatetime | None = Field(description="폐기 시각. 사용 중이면 `null`")
    last_used_at: AwareDatetime | None = Field(
        description="마지막 사용 시각 (최대 1분 단위로 갱신). 한 번도 안 썼으면 `null`"
    )


class StoreKeyCreateRequest(ApiModel):
    label: KeyLabel = Field(
        description="키 이름. 어느 기기인지 알아볼 용도 (앞뒤 공백 제거 후 1~50자)",
        examples=["Counter POS"],
    )


class StoreKeyCreateResponse(ApiModel):
    id: str = Field(description="기기 키 id", examples=["3"])
    label: str = Field(description="키 이름", examples=["Counter POS"])
    key: str = Field(
        description="키 원문. **이 응답에서 한 번만** 나온다. 기기의 `X-Store-Key` 헤더에 넣는다",
        examples=["sk_live_<43자 난수>"],
    )


class StoreSettings(ApiModel):
    name: str = Field(description="매장 이름", examples=["데모 카페"])
    stamp_goal: int = Field(description="쿠폰 1장에 필요한 스탬프 수", examples=[10])
    cooldown_sec: int = Field(
        description="같은 손님이 다시 적립할 수 있을 때까지의 시간(초). `0`이면 제한 없음",
        examples=[600],
    )
    manual_issue_enabled: bool = Field(
        description="수동 QR 발급 허용 여부. `false`면 매장 기기와 점주 화면 모두 수동 발급이 "
        "`403 MANUAL_DISABLED`로 거절된다. 자동 발급에는 영향이 없다"
    )


class StoreSettingsUpdate(ApiModel):
    """보낸 항목만 바뀐다. 최소 1개는 있어야 하고 `null`은 보낼 수 없다."""

    # The None defaults only mean "not sent": defaults are not validated, an explicit null is.
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=STORE_NAME_MAX)
    ] = Field(
        default=None, description="매장 이름 (앞뒤 공백 제거 후 1~100자)", examples=["데모 카페"]
    )
    stamp_goal: StrictInt = Field(
        default=None,
        ge=1,
        le=STAMP_GOAL_MAX,
        description="쿠폰 1장에 필요한 스탬프 수 (1~50). 모은 스탬프는 그대로 두고 다음 적립부터 "
        "새 목표로 계산한다",
        examples=[10],
    )
    cooldown_sec: StrictInt = Field(
        default=None,
        ge=0,
        le=COOLDOWN_SEC_MAX,
        description="재적립 대기 시간(초), 0~604800(7일). 이미 대기 중인 손님에게도 바로 적용된다",
        examples=[600],
    )
    manual_issue_enabled: StrictBool = Field(default=None, description="수동 QR 발급 허용 여부")

    @model_validator(mode="after")
    def _not_empty(self) -> StoreSettingsUpdate:
        if not self.model_fields_set:
            raise ValueError("at least one setting is required")
        return self


class StoreTransferRequest(ApiModel):
    new_owner_id: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=PUBLIC_ID_LEN)
    ] = Field(
        description="새 점주의 회원 id. 새 점주가 로그인한 뒤 `GET /api/auth/me`(점주 관리 화면의 "
        '"내 ID")에서 확인한다'
    )


class ManualQrTokenRequest(ApiModel):
    reason: Reason = Field(
        description="수동 발급 사유 (필수, 앞뒤 공백 제거 후 1~200자)",
        examples=["card terminal down"],
    )


class Issuer(ApiModel):
    kind: Literal["key", "user"] = Field(description="`key` 기기 키 / `user` 점주")
    label: str = Field(
        description="기기 키 이름, 또는 점주 닉네임 (없으면 `점주`)", examples=["Counter POS"]
    )


class Claimer(ApiModel):
    code: str = Field(
        description="손님의 매장별 익명 번호. 같은 매장에서는 같은 손님이 항상 같은 번호이고, "
        "매장이 다르면 번호도 다르다. 닉네임이나 회원 id는 나오지 않는다",
        examples=["7KQ2MD"],
    )
    manual_claims_7d: int = Field(
        description="이 적립 시점까지 7일 동안 같은 손님이 이 매장에서 받은 수동 적립 수 "
        "(이 적립 포함)",
        examples=[3],
    )
    repeat_warning: bool = Field(
        description="수동 적립이면서 `manual_claims_7d`가 3 이상이면 `true`. 확인용 표시이며 "
        "적립을 막지는 않는다"
    )


class IssuanceLogEntry(ApiModel):
    id: str = Field(description="발급 기록 id. 다음 페이지 조회 시 `before`에 넣는다")
    state: QrState = Field(description="`auto` 자동 발급 / `manual` 수동 발급")
    reason: str | None = Field(description="수동 발급 사유. `auto`면 `null`")
    issued_by: Issuer = Field(description="발급 주체")
    created_at: AwareDatetime = Field(description="발급 시각")
    status: QrTokenStatusValue = Field(
        description="`issued` 적립 대기 / `claimed` 적립됨 / `expired` 만료"
    )
    claimed_at: AwareDatetime | None = Field(description="적립 시각. 적립 전이면 `null`")
    claimed_by: Claimer | None = Field(description="적립한 손님 (익명). 적립 전이면 `null`")


class StateCounts(ApiModel):
    auto: int = Field(default=0, description="자동 발급 건수")
    manual: int = Field(default=0, description="수동 발급 건수")


class StatsResponse(ApiModel):
    days: int = Field(description="집계 기간 (지금부터 `days` * 24시간 전까지)", examples=[7])
    issued: StateCounts = Field(description="기간 내 발급된 QR 수")
    claimed: StateCounts = Field(
        description="기간 내 발급된 QR 중 적립된 수 (`issued`를 넘지 않음)"
    )
    coupons_issued: int = Field(
        description="기간 내 발급된 쿠폰 수. 손님이 탈퇴해 쿠폰이 삭제되면 함께 줄어든다"
    )
