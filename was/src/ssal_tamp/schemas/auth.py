from ssal_tamp.schemas.common import ApiModel


class MeResponse(ApiModel):
    id: str
    nickname: str | None
