import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel

from ssal_tamp.core.errors import AppError, ErrorCode, register_error_handlers


class Body(BaseModel):
    token: str


def _app() -> FastAPI:
    app = FastAPI()
    register_error_handlers(app)

    @app.get("/app-error")
    async def app_error() -> None:
        raise AppError.token_used()

    @app.get("/custom")
    async def custom() -> None:
        raise AppError("COOLDOWN", 429, "wait", headers={"Retry-After": "30"})

    @app.post("/validate")
    async def validate(body: Body) -> dict:
        return {}

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("secret internal detail")

    return app


@pytest.fixture
async def c():
    transport = ASGITransport(app=_app(), raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def test_app_error_format(c: AsyncClient) -> None:
    res = await c.get("/app-error")
    assert res.status_code == 409
    assert res.json() == {"error": {"code": "TOKEN_USED", "message": "Token has already been used"}}


async def test_app_error_headers(c: AsyncClient) -> None:
    res = await c.get("/custom")
    assert res.status_code == 429
    assert res.headers["retry-after"] == "30"
    assert res.json()["error"]["code"] == "COOLDOWN"


@pytest.mark.parametrize(
    ("factory", "code", "status"),
    [
        (AppError.unauthorized, "UNAUTHORIZED", 401),
        (AppError.store_key_invalid, "STORE_KEY_INVALID", 401),
        (AppError.token_invalid, "TOKEN_INVALID", 404),
        (AppError.token_expired, "TOKEN_EXPIRED", 410),
        (AppError.token_used, "TOKEN_USED", 409),
        (AppError.cooldown, "COOLDOWN", 429),
        (AppError.rate_limited, "RATE_LIMITED", 429),
        (AppError.manual_disabled, "MANUAL_DISABLED", 403),
        (AppError.user_not_found, "USER_NOT_FOUND", 404),
    ],
)
def test_contract_codes(factory, code: str, status: int) -> None:
    err = factory()
    assert (err.code, err.http_status) == (code, status)


async def test_validation_error(c: AsyncClient) -> None:
    res = await c.post("/validate", json={"token": 123, "extra": "sk_live_should_not_echo"})
    assert res.status_code == 422
    body = res.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message"}
    assert body["error"]["code"] == ErrorCode.VALIDATION_ERROR
    assert "sk_live_should_not_echo" not in res.text


async def test_validation_error_missing_body(c: AsyncClient) -> None:
    res = await c.post("/validate")
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_not_found_uses_error_format(c: AsyncClient) -> None:
    res = await c.get("/nope")
    assert res.status_code == 404
    assert res.json() == {"error": {"code": "NOT_FOUND", "message": "Not Found"}}


async def test_unhandled_error_is_opaque(c: AsyncClient) -> None:
    res = await c.get("/boom")
    assert res.status_code == 500
    assert res.json() == {"error": {"code": "INTERNAL_ERROR", "message": "Internal server error"}}
    assert "secret" not in res.text
