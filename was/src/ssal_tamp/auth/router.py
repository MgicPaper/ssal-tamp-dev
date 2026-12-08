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
from ssal_tamp.schemas.common import ApiModel, ErrorResponse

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


@router.get(
    "/kakao/login",
    status_code=302,
    response_class=RedirectResponse,
    summary="카카오 로그인 시작",
    description="""브라우저를 이 주소로 **페이지 이동**시킨다 (fetch·XHR 아님).
카카오 인가 페이지로 302.

- 서버가 1회용 state를 서명 쿠키로 저장한다 (10분 유효).
- 카카오 키가 설정되지 않았으면 `302 /?login_error=KAKAO_NOT_CONFIGURED`.

Swagger의 "Try it out"으로는 동작을 확인할 수 없다 (리다이렉트).""",
    response_description="카카오 인가 페이지로 이동",
)
async def kakao_login(
    next: str | None = Query(
        default=None,
        description="로그인 후 돌아올 같은 사이트 내 경로 (예: `/c/<token>`). "
        "외부 주소·`//`로 시작하는 값 등은 무시하고 `/`로 돌아온다",
    ),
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


@router.get(
    "/kakao/callback",
    status_code=302,
    response_class=RedirectResponse,
    summary="카카오 로그인 콜백",
    description="""카카오가 호출한다. 카카오 콘솔의 **Redirect URI**로 등록하는 주소
(`<PUBLIC_BASE_URL>/api/auth/kakao/callback`). 직접 호출할 일은 없다.

- 성공: 유저 생성/조회 → 세션 쿠키 발급 → `next`로 302
- 사용자가 동의 취소: 로그인 없이 `next`로 302
- 실패: `302 /?login_error=<code>`
  - `OAUTH_STATE_INVALID` state 없음·불일치·만료
  - `KAKAO_LOGIN_FAILED` 카카오 토큰/프로필 조회 실패
  - `KAKAO_NOT_CONFIGURED` 카카오 키 미설정""",
    response_description="`next` 또는 `/?login_error=<code>`로 이동",
)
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


@router.get(
    "/me",
    response_model=MeResponse,
    summary="내 정보 (로그인 확인)",
    description="SPA는 이 API의 `200`/`401`로 로그인 여부를 판단한다.",
    responses={401: {"model": ErrorResponse, "description": "`UNAUTHORIZED`: 비로그인"}},
)
async def me(user: User = Depends(get_current_user)) -> MeResponse:
    return MeResponse(id=user.id, nickname=user.nickname)


@router.post(
    "/logout",
    status_code=204,
    response_class=Response,
    summary="로그아웃",
    description="현재 세션을 서버에서 폐기하고 쿠키를 지운다. 로그인 안 한 상태여도 항상 `204`.",
)
async def logout(
    request: Request,
    settings: Settings = Depends(get_settings),
    db: AsyncSession = Depends(get_session),
) -> Response:
    # Idempotent: always 204.
    token = request.cookies.get(session_cookie_name(settings))
    if token:
        await revoke_session_token(db, token)
        await db.commit()
    response = Response(status_code=204)
    clear_session_cookie(response, settings)
    return response


class DevLoginRequest(ApiModel):
    kakao_id: str = Field(
        min_length=1,
        max_length=64,
        description="가짜 카카오 id. 같은 값이면 같은 계정으로 로그인된다",
        examples=["test-user-1"],
    )
    nickname: str | None = Field(
        default=None, max_length=100, description="닉네임 (선택)", examples=["테스터"]
    )


@dev_router.post(
    "/login",
    response_model=MeResponse,
    summary="개발용 로그인",
    description="카카오 없이 아무 `kakao_id`로나 로그인하고 세션 쿠키를 받는다. "
    "Swagger에서 세션 API를 시험할 때 먼저 호출한다. **dev 전용**, 그 외 환경에서는 404.",
)
async def dev_login(
    body: DevLoginRequest,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_settings),
    db: AsyncSession = Depends(get_session),
) -> MeResponse:
    # Only mounted when dev login is active (see main.create_app); this is a second guard.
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
    dev_login: bool = Field(description="항상 `true` (꺼져 있으면 이 API 자체가 404)")


@dev_router.get(
    "/status",
    response_model=DevStatusResponse,
    summary="개발용 로그인 사용 가능 여부",
    description="SPA가 개발용 로그인 버튼을 띄울지 판단한다. 개발용 로그인과 같은 조건에서만 "
    "존재하며, 그 외에는 404.",
)
async def dev_status(settings: Settings = Depends(get_settings)) -> DevStatusResponse:
    # Mounted under exactly the same conditions as dev login, so it 404s otherwise.
    if not settings.dev_login_active:
        raise AppError("NOT_FOUND", 404, "Not Found")
    return DevStatusResponse(dev_login=True)


# --------------------------------------------------------------------------- withdrawal


class WithdrawRequest(ApiModel):
    confirm: StrictBool = Field(
        description='반드시 JSON `true` (`"true"`, `1` 등은 422). 실수로 탈퇴하는 것을 막는다'
    )

    @field_validator("confirm")
    @classmethod
    def _must_confirm(cls, v: bool) -> bool:
        if v is not True:
            raise ValueError("confirm must be true")
        return v


@account_router.post(
    "/withdraw",
    status_code=204,
    response_class=Response,
    summary="회원 탈퇴",
    description="""**되돌릴 수 없다.** 성공하면 `204`와 함께 세션 쿠키가 지워진다.

- 모든 세션 폐기, 카카오 연결 끊기 (서버에 `KAKAO_ADMIN_KEY`가 있을 때)
- 카카오 id를 식별 불가능한 값으로 교체, 닉네임 삭제
- 스탬프 카드·쿠폰·매장 멤버십 삭제 (적립 기록은 익명으로 매장 통계에만 남음)
- 같은 카카오 계정으로 다시 로그인하면 **새 계정**, 0개부터 시작""",
    responses={401: {"model": ErrorResponse, "description": "`UNAUTHORIZED`: 로그인 필요"}},
)
async def withdraw(
    body: WithdrawRequest,
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    db: AsyncSession = Depends(get_session),
    kakao: KakaoAuthService = Depends(get_kakao_service),
) -> Response:
    # Irreversible account withdrawal (ARCHITECTURE.md 3-1, I2 option B).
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
