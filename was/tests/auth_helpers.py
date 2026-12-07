"""Shared fixtures/helpers for the auth and CSRF tests."""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field

import httpx
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ssal_tamp.auth.kakao_service import KakaoAuthService, get_kakao_service
from ssal_tamp.core.config import Settings, get_settings
from ssal_tamp.core.db import get_session

ORIGIN = "http://localhost:5173"
SAFE_HEADERS = {"Origin": ORIGIN}


def make_settings(**overrides) -> Settings:
    values = {
        "app_env": "test",
        "kakao_rest_api_key": "rest-key",
        "kakao_client_secret": "client-secret",
        "kakao_redirect_uri": "http://localhost:5173/api/auth/kakao/callback",
        "session_secret": "s" * 48,
        "public_base_url": ORIGIN,
        "session_ttl_days": 60,
        "allowed_origins": "",
        "dev_login_enabled": False,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


@dataclass
class FakeKakao:
    """Programmable Kakao endpoints served through httpx.MockTransport."""

    kakao_id: object = 4242
    nickname: str | None = "Kim"
    token_status: int = 200
    me_status: int = 200
    raise_network: bool = False
    unlink_status: int = 200
    requests: list[httpx.Request] = field(default_factory=list)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.raise_network:
            raise httpx.ConnectTimeout("timeout", request=request)
        if request.url.host == "kauth.kakao.com" and request.url.path == "/oauth/token":
            if self.token_status != 200:
                return httpx.Response(self.token_status, json={"error": "invalid_grant"})
            return httpx.Response(
                200, json={"access_token": "kakao-access-xyz", "refresh_token": "kakao-ref"}
            )
        if request.url.host == "kapi.kakao.com" and request.url.path == "/v2/user/me":
            assert request.headers["authorization"] == "Bearer kakao-access-xyz"
            if self.me_status != 200:
                return httpx.Response(self.me_status, json={"msg": "nope"})
            body: dict = {"id": self.kakao_id}
            if self.nickname is not None:
                body["properties"] = {"nickname": self.nickname}
            return httpx.Response(200, json=body)
        if request.url.host == "kapi.kakao.com" and request.url.path == "/v1/user/unlink":
            return httpx.Response(self.unlink_status, json={"id": 4242})
        return httpx.Response(404)


def build_app(
    sm: async_sessionmaker[AsyncSession],
    settings: Settings,
    kakao: FakeKakao,
    create: Callable[[], FastAPI] | None = None,
) -> FastAPI:
    from ssal_tamp.main import create_app

    app = (create or create_app)()

    async def _session() -> AsyncIterator[AsyncSession]:
        async with sm() as s:
            yield s

    async def _kakao() -> AsyncIterator[KakaoAuthService]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(kakao.handler)) as c:
            yield KakaoAuthService(settings, c)

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_kakao_service] = _kakao
    return app


def client_for(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8000")
