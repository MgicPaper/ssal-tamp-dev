"""Server-side Kakao OAuth: authorize URL, code -> token exchange, user lookup.

Kakao access/refresh tokens live only in local variables here: they are never
persisted, logged, or sent to the browser (ARCHITECTURE.md 5-5).
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx
from fastapi import Depends

from ssal_tamp.core.config import Settings, get_settings
from ssal_tamp.core.errors import AppError

AUTHORIZE_URL = "https://kauth.kakao.com/oauth/authorize"
TOKEN_URL = "https://kauth.kakao.com/oauth/token"  # noqa: S105 (URL, not a secret)
USER_ME_URL = "https://kapi.kakao.com/v2/user/me"
NICKNAME_MAX_LEN = 100


@dataclass(frozen=True)
class KakaoProfile:
    kakao_id: str
    nickname: str | None


def kakao_failed() -> AppError:
    # Deliberately generic: never echo Kakao responses (they may contain tokens).
    return AppError("KAKAO_LOGIN_FAILED", 502, "Kakao login failed")


def kakao_not_configured() -> AppError:
    return AppError("KAKAO_NOT_CONFIGURED", 503, "Kakao login is not configured")


class KakaoAuthService:
    def __init__(self, settings: Settings, client: httpx.AsyncClient) -> None:
        self._settings = settings
        self._client = client

    @property
    def configured(self) -> bool:
        return bool(self._settings.kakao_rest_api_key.get_secret_value())

    def authorize_url(self, state: str) -> str:
        query = urlencode(
            {
                "client_id": self._settings.kakao_rest_api_key.get_secret_value(),
                "redirect_uri": self._settings.kakao_redirect_uri,
                "response_type": "code",
                "state": state,
            }
        )
        return f"{AUTHORIZE_URL}?{query}"

    async def fetch_profile(self, code: str) -> KakaoProfile:
        """Exchange the authorization code and return the Kakao user. Raises
        KAKAO_LOGIN_FAILED (502) on any Kakao or network error."""
        try:
            access_token = await self._exchange_code(code)
            return await self._get_profile(access_token)
        except httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError:
            # `from None`: don't chain exceptions that might reference request data.
            raise kakao_failed() from None

    async def _exchange_code(self, code: str) -> str:
        form = {
            "grant_type": "authorization_code",
            "client_id": self._settings.kakao_rest_api_key.get_secret_value(),
            "redirect_uri": self._settings.kakao_redirect_uri,
            "code": code,
        }
        secret = self._settings.kakao_client_secret.get_secret_value()
        if secret:
            form["client_secret"] = secret
        res = await self._client.post(
            TOKEN_URL,
            data=form,
            headers={"Content-Type": "application/x-www-form-urlencoded;charset=utf-8"},
        )
        res.raise_for_status()
        token = res.json()["access_token"]
        if not isinstance(token, str) or not token:
            raise ValueError("no access_token")
        return token

    async def _get_profile(self, access_token: str) -> KakaoProfile:
        res = await self._client.get(
            USER_ME_URL, headers={"Authorization": f"Bearer {access_token}"}
        )
        res.raise_for_status()
        data = res.json()
        kakao_id = data["id"]
        if isinstance(kakao_id, bool) or not isinstance(kakao_id, int | str) or not kakao_id:
            raise ValueError("bad id")
        nickname = (data.get("properties") or {}).get("nickname") or (
            (data.get("kakao_account") or {}).get("profile") or {}
        ).get("nickname")
        if not isinstance(nickname, str) or not nickname.strip():
            nickname = None
        else:
            nickname = nickname.strip()[:NICKNAME_MAX_LEN]
        return KakaoProfile(kakao_id=str(kakao_id), nickname=nickname)


async def get_kakao_service(
    settings: Settings = Depends(get_settings),
) -> AsyncIterator[KakaoAuthService]:
    """FastAPI dependency. Tests override it with a service using httpx.MockTransport."""
    timeout = httpx.Timeout(settings.kakao_http_timeout_seconds, connect=3.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        yield KakaoAuthService(settings, client)
