# ruff: noqa: E501 (markdown tables)
"""OpenAPI (Swagger) metadata: the service overview and the tag descriptions.

Shown at /api/docs in dev only. Keep in sync with API.md (the long-form reference).
"""

APP_DESCRIPTION = """
초경량 온라인 스탬프 서비스 API. 매장이 결제마다 **일회용 QR**을 띄우고, 손님이 찍으면
카카오 로그인 후 자동으로 적립된다. 전체 설명서는 저장소의 `API.md`.

## 인증

| 방식 | 대상 | 전달 |
|---|---|---|
| 세션 쿠키 | 손님, 점주 | `sst_session` (http) / `__Host-sst_session` (https) HttpOnly 쿠키. 카카오 로그인으로 발급, 60일 슬라이딩·최대 180일 |
| 기기 키 | 매장 기기 (POS, 태블릿) | `X-Store-Key: sk_live_...` 헤더. 점주가 `/api/admin`에서 발급 |
| 없음 | 누구나 | `public`, `health` |

Swagger에서 세션 API를 시험하려면 같은 브라우저에서 먼저 로그인한다
(dev: `POST /api/auth/dev/login`). 쿠키는 브라우저가 자동으로 보낸다.

**CSRF:** 세션 쿠키로 인증하는 POST는 `Origin` 헤더가 서비스 주소와 같아야 한다
(아니면 `403 CSRF_REJECTED`). 브라우저·Swagger는 자동으로 붙이고, curl은
`-H "Origin: <서비스 주소>"`를 직접 넣어야 한다. `X-Store-Key`가 있는 `/api/store/*`는 예외.

## 에러

모든 에러는 `{"error": {"code": str, "message": str}}`. 화면 분기는 `code`로 하고,
`message`는 디버깅용 영문이다.

| code | HTTP | 의미 |
|---|---|---|
| `UNAUTHORIZED` | 401 | 로그인 필요 |
| `STORE_KEY_INVALID` | 401 | 기기 키 없음·무효·폐기 (구분하지 않음) |
| `CSRF_REJECTED` | 403 | Origin 불일치 |
| `NOT_FOUND` | 404 | 경로 없음, 또는 내가 owner가 아닌 매장 |
| `TOKEN_INVALID` | 404 | 없는 QR, 또는 다른 매장의 QR id |
| `TOKEN_USED` | 409 | 다른 사람이 이미 쓴 QR |
| `TOKEN_EXPIRED` | 410 | 만료된 QR |
| `VALIDATION_ERROR` | 422 | 입력 오류. `message`에 위치 (예: `Invalid request: body.reason`) |
| `COOLDOWN` | 429 | 같은 매장 재적립 대기. `Retry-After`(초) 포함 |
| `RATE_LIMITED` | 429 | 요청 과다. `Retry-After`(초) 포함 |
| `MANUAL_DISABLED` | 403 | 점주가 수동 발급을 꺼 둔 매장 |
| `USER_NOT_FOUND` | 404 | 점주 변경 대상 회원이 없음 (탈퇴 포함) |

## 공통

- 시각은 ISO 8601 UTC. 매장은 `public_id`(UUID)로만 노출한다.
- 요청 본문에 정의되지 않은 필드를 보내면 `422`.
- nginx가 IP별 rate limit을 건다 (예: 적립 20회/분, 기기 API 5회/초).
"""

OPENAPI_TAGS = [
    {
        "name": "store",
        "description": "**매장 기기용** (`X-Store-Key`). 결제마다 일회용 QR을 발급하고 적립 여부를 "
        "폴링한다. POS·태블릿·`/store` 화면이 호출한다.",
    },
    {
        "name": "auth",
        "description": "카카오 로그인, 내 정보, 로그아웃. 로그인/콜백은 브라우저 **페이지 이동**용이며 "
        "실패는 JSON이 아니라 `302 /?login_error=<code>`로 전달된다.",
    },
    {
        "name": "stamps",
        "description": "**손님용** (세션). QR 토큰으로 적립한다.",
    },
    {
        "name": "me",
        "description": "**손님용** (세션). 내 스탬프 카드, 쿠폰, 회원 탈퇴.",
    },
    {
        "name": "public",
        "description": "인증 없음. 로그인 전 QR 미리보기, 행사 매장.",
    },
    {
        "name": "admin",
        "description": "**점주용** (세션 + 해당 매장 `owner` 멤버십). 기기 키 관리, 수동 QR 발급, "
        "발급 기록, 통계. 내가 owner가 아닌 매장은 존재 여부를 숨기려고 `404 NOT_FOUND`. "
        "점주 등록은 운영자 스크립트 `add_owner`로만 한다.",
    },
    {
        "name": "auth-dev",
        "description": "**개발 전용.** `APP_ENV=dev` + `DEV_LOGIN_ENABLED=true` + loopback(또는 "
        "opt-in한 사설 IP)일 때만 존재하고, 그 외에는 404. 카카오 없이 아무 계정으로 로그인.",
    },
    {"name": "health", "description": "헬스 체크."},
]
