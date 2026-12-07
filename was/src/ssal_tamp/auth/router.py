"""/api/auth routes: Kakao login/callback, me, logout, unlink webhook, the dev-only
login/status, and POST /api/me/withdraw (owned here because it is session/Kakao logic)."""

import logging
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import RedirectResponse, Response
from pydantic import Field, StrictBool, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from ssal_tamp.auth.deps import get_current_user
from ssal_tamp.auth.kakao_service import (
    KakaoAuthService,
    get_kakao_service,
    kakao_failed,
    kakao_not_configured,
)
from ssal_tamp.auth.next_url import safe_next
from ssal_tamp.auth.oauth_state import (
    STATE_TTL_SECONDS,
    OAuthState,
    decode_state_cookie,
    encode_state_cookie,
    state_cookie_name,
    state_cookie_path,
)
from ssal_tamp.auth.session_service import (
    clear_session_cookie,
    revoke_session_token,
    session_cookie_name,
    start_login,
)
from ssal_tamp.auth.withdrawal import (
    is_tombstone,
    kakao_ref,
    withdraw_by_kakao_id,
    withdraw_user,
)
from ssal_tamp.core.config import Settings, get_settings, normalize_origin
from ssal_tamp.core.db import get_session
from ssal_tamp.core.errors import AppError
from ssal_tamp.core.security import constant_time_equals, generate_token
from ssal_tamp.models import User
from ssal_tamp.schemas.auth import MeResponse
from ssal_tamp.schemas.common import ApiModel

MAX_CODE_LEN = 1024
MAX_STATE_LEN = 256

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])
dev_router = APIRouter(prefix="/api/auth/dev", tags=["auth-dev"])
account_router = APIRouter(prefix="/api/me", tags=["me"])


def oauth_state_invalid() -> AppError:
    return AppError("OAUTH_STATE_INVALID", 400, "Login session expired or invalid; try again")


def _redirect(settings: Settings, path: str) -> RedirectResponse:
    """302 to `path` on the SPA's origin. `path` must already be safe_next()-validated.
    Using PUBLIC_BASE_URL's origin (not a relative Location) keeps dev working when the
    Kakao callback hits the API port directly."""
    base = normalize_origin(settings.public_base_url) or ""
    return RedirectResponse(base + path, status_code=302)


# Codes that may appear in `/?login_error=<CODE>` (ARCHITECTURE.md 3-1). Nothing else is
# ever put in that URL.
LOGIN_ERROR_CODES = frozenset({"OAUTH_STATE_INVALID", "KAKAO_LOGIN_FAILED", "KAKAO_NOT_CONFIGURED"})


def _login_error_redirect(settings: Settings, err: AppError) -> RedirectResponse:
    """Login/callback are top-level navigations: send errors back to the SPA as a 302
    instead of stranding the user on a JSON body."""
    code = err.code if err.code in LOGIN_ERROR_CODES else "KAKAO_LOGIN_FAILED"
    return _redirect(settings, f"/?login_error={code}")


def _delete_state_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        state_cookie_name(settings),
        path=state_cookie_path(settings),
        secure=settings.secure_cookies,
        httponly=True,
        samesite="lax",
    )


@router.get("/kakao/login", status_code=302, response_class=RedirectResponse)
async def kakao_login(
    next: str | None = Query(default=None),
    settings: Settings = Depends(get_settings),
    kakao: KakaoAuthService = Depends(get_kakao_service),
) -> RedirectResponse:
    if not kakao.configured:
        response = _login_error_redirect(settings, kakao_not_configured())
        _delete_state_cookie(response, settings)
        return response
    state = OAuthState(state=generate_token(), next=safe_next(next))
    response = RedirectResponse(kakao.authorize_url(state.state), status_code=302)
    response.set_cookie(
        state_cookie_name(settings),
        encode_state_cookie(state, settings),
        max_age=STATE_TTL_SECONDS,
        path=state_cookie_path(settings),
        secure=settings.secure_cookies,
        httponly=True,
        samesite="lax",
    )
    return response


@router.get("/kakao/callback", status_code=302, response_class=RedirectResponse)
async def kakao_callback(
    request: Request,
    # No max_length here: a 422 JSON body would strand the user; oversize values are
    # handled below as login errors instead.
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    settings: Settings = Depends(get_settings),
    kakao: KakaoAuthService = Depends(get_kakao_service),
    db: AsyncSession = Depends(get_session),
) -> Response:
    try:
        saved = decode_state_cookie(request.cookies.get(state_cookie_name(settings)), settings)
        if (
            saved is None
            or not state
            or len(state) > MAX_STATE_LEN
            or not constant_time_equals(state, saved.state)
        ):
            raise oauth_state_invalid()
        if error is not None:
            # User cancelled consent (error=access_denied) or Kakao refused: no login.
            response = _redirect(settings, saved.next)
        else:
            if not code or len(code) > MAX_CODE_LEN:
                raise kakao_failed()
            profile = await kakao.fetch_profile(code)
            response = _redirect(settings, saved.next)
            await start_login(
                db,
                response,
                settings,
                kakao_id=profile.kakao_id,
                nickname=profile.nickname,
                previous_token=request.cookies.get(session_cookie_name(settings)),
            )
    except AppError as err:
        response = _login_error_redirect(settings, err)
    # The state is single-use: clear it on every outcome.
    _delete_state_cookie(response, settings)
    return response


@router.get("/me", response_model=MeResponse)
async def me(user: User = Depends(get_current_user)) -> MeResponse:
    return MeResponse(id=user.id, nickname=user.nickname)


@router.post("/logout", status_code=204, response_class=Response)
async def logout(
    request: Request,
    settings: Settings = Depends(get_settings),
    db: AsyncSession = Depends(get_session),
) -> Response:
    """Revoke the current session and clear the cookie. Idempotent: always 204."""
    token = request.cookies.get(session_cookie_name(settings))
    if token:
        await revoke_session_token(db, token)
        await db.commit()
    response = Response(status_code=204)
    clear_session_cookie(response, settings)
    return response


class DevLoginRequest(ApiModel):
    kakao_id: str = Field(min_length=1, max_length=64)
    nickname: str | None = Field(default=None, max_length=100)


@dev_router.post("/login", response_model=MeResponse)
async def dev_login(
    body: DevLoginRequest,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_settings),
    db: AsyncSession = Depends(get_session),
) -> MeResponse:
    """Log in as any kakao_id without Kakao. Only mounted when APP_ENV=dev and
    DEV_LOGIN_ENABLED=true (see main.create_app); the check below is a second guard."""
    if not settings.dev_login_active:
        raise AppError("NOT_FOUND", 404, "Not Found")
    if is_tombstone(body.kakao_id):
        raise AppError("VALIDATION_ERROR", 422, "Invalid request: kakao_id")
    user = await start_login(
        db,
        response,
        settings,
        kakao_id=body.kakao_id,
        nickname=body.nickname,
        previous_token=request.cookies.get(session_cookie_name(settings)),
    )
    return MeResponse(id=user.id, nickname=user.nickname)


class DevStatusResponse(ApiModel):
    dev_login: bool


@dev_router.get("/status", response_model=DevStatusResponse)
async def dev_status(settings: Settings = Depends(get_settings)) -> DevStatusResponse:
    """Lets the SPA decide at runtime whether to show a dev login button. Mounted under
    exactly the same conditions as dev login, so it 404s otherwise."""
    if not settings.dev_login_active:
        raise AppError("NOT_FOUND", 404, "Not Found")
    return DevStatusResponse(dev_login=True)


# --------------------------------------------------------------------------- withdrawal


class WithdrawRequest(ApiModel):
    confirm: StrictBool

    @field_validator("confirm")
    @classmethod
    def _must_confirm(cls, v: bool) -> bool:
        if v is not True:
            raise ValueError("confirm must be true")
        return v


@account_router.post("/withdraw", status_code=204, response_class=Response)
async def withdraw(
    body: WithdrawRequest,
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    db: AsyncSession = Depends(get_session),
    kakao: KakaoAuthService = Depends(get_kakao_service),
) -> Response:
    """Irreversible account withdrawal (ARCHITECTURE.md 3-1, I2 option B)."""
    original_kakao_id = await withdraw_user(db, user)
    if original_kakao_id is not None:
        # After the commit: a Kakao failure is logged and never undoes the withdrawal.
        await kakao.unlink_user(original_kakao_id)
    response = Response(status_code=204)
    clear_session_cookie(response, settings)
    return response


# --------------------------------------------------------------------------- unlink webhook


async def _webhook_params(request: Request) -> dict[str, str]:
    """Kakao sends GET with a query string or POST with a form body (same names)."""
    params = {k: v for k, v in request.query_params.items()}
    if request.method == "POST":
        body = (await request.body())[:8192].decode("utf-8", errors="replace")
        for k, values in parse_qs(body, keep_blank_values=True).items():
            params[k] = values[0]
    return params


@router.api_route(
    "/kakao/unlink-webhook",
    methods=["GET", "POST"],
    status_code=200,
    response_class=Response,
    include_in_schema=False,  # server-to-server; also avoids a duplicate operation id
)
async def kakao_unlink_webhook(
    request: Request,
    settings: Settings = Depends(get_settings),
    db: AsyncSession = Depends(get_session),
) -> Response:
    """Kakao "연결 해제 웹훅": https://developers.kakao.com/docs/ko/kakaologin/callback#unlink

    Authenticated by `Authorization: KakaoAK <primary admin key>` (constant-time compare).
    Once authenticated it always answers 200 (Kakao expects 200 within 3 s even for
    unknown users), applying the same withdrawal as POST /api/me/withdraw. Kakao has
    already unlinked the user, so the unlink API is not called again.
    """
    key = settings.webhook_admin_key
    if not key:
        logger.warning("unlink webhook rejected: KAKAO_ADMIN_KEY is not configured")
        raise AppError.unauthorized("Webhook authentication failed")
    supplied = request.headers.get("authorization", "")
    if not constant_time_equals(supplied, f"KakaoAK {key}"):
        logger.warning("unlink webhook rejected: bad Authorization header")
        raise AppError.unauthorized("Webhook authentication failed")

    params = await _webhook_params(request)
    app_id = params.get("app_id", "")
    if settings.kakao_app_id and app_id and app_id != settings.kakao_app_id:
        logger.warning("unlink webhook ignored: app_id mismatch")
        return Response(status_code=200)
    kakao_id = params.get("user_id", "").strip()
    if not kakao_id.isdigit():
        logger.warning("unlink webhook ignored: missing or non-numeric user_id")
        return Response(status_code=200)
    withdrawn = await withdraw_by_kakao_id(db, kakao_id)
    logger.info(
        "unlink webhook: referrer_type=%s kakao_ref=%s withdrawn=%s",
        params.get("referrer_type", "")[:40],
        kakao_ref(kakao_id),
        withdrawn,
    )
    return Response(status_code=200)
