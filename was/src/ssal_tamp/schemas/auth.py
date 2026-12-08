from pydantic import Field

from ssal_tamp.schemas.common import ApiModel


class MeResponse(ApiModel):
    id: str = Field(description="유저 id. 점주 등록(`add_owner --user`)에 쓰인다")
    nickname: str | None = Field(
        description="카카오 닉네임. 카카오 동의항목에서 닉네임 동의를 안 했으면 `null`",
        examples=["홍길동"],
    )
