from pydantic import BaseModel, ConfigDict, Field


class ApiModel(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")


class StoreRef(ApiModel):
    """매장 참조. 외부에는 내부 정수 id 대신 `public_id`만 노출한다."""

    public_id: str = Field(
        description="매장 공개 id (UUID)", examples=["01a2512b-2d78-76fe-89fc-2fe1b5d4cf7b"]
    )
    name: str = Field(description="매장 이름", examples=["데모 카페"])


class ErrorDetail(ApiModel):
    code: str = Field(
        description="에러 코드. 화면 분기는 이 값으로 한다 (서비스 개요의 에러 표 참고)",
        examples=["TOKEN_EXPIRED"],
    )
    message: str = Field(description="디버깅용 영문 메시지", examples=["Token has expired"])


class ErrorResponse(ApiModel):
    """모든 에러 응답의 공통 형식."""

    error: ErrorDetail


class HealthResponse(ApiModel):
    status: str = Field(default="ok", description="항상 `ok`")
