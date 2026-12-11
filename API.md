# ssal-tamp API 문서

> 기준: `main` (2026-12-08) · 구현: `was/src/ssal_tamp/*/router.py`
> 설계 배경과 결정 이유는 [`ARCHITECTURE.md`](ARCHITECTURE.md) §3-1. 이 문서와 코드가 다르면 코드가 맞고, 이 문서를 고친다.
> dev 모드(`APP_ENV=dev`)에서는 Swagger UI `/api/docs`, 스키마 `/api/openapi.json`도 열린다 (prod에서는 404).

## 목차

1. [공통 규칙](#1-공통-규칙)
2. [인증 방식](#2-인증-방식)
3. [에러](#3-에러)
4. [엔드포인트 요약](#4-엔드포인트-요약)
5. [매장 기기 API `/api/store`](#5-매장-기기-api-apistore)
6. [소비자 API `/api/auth` `/api/stamps` `/api/me`](#6-소비자-api)
7. [공개 API `/api/public`](#7-공개-api-apipublic)
8. [점주 API `/api/admin`](#8-점주-api-apiadmin)
9. [개발 전용 API `/api/auth/dev`](#9-개발-전용-api-apiauthdev)
10. [서버 간 API (카카오 웹훅)](#10-서버-간-api)
11. [Rate limit](#11-rate-limit)
12. [예정 API](#12-예정-api)

---

## 1. 공통 규칙

- 요청·응답 본문은 JSON (`Content-Type: application/json`). 요청 본문은 최대 16KB.
- 정의되지 않은 필드를 보내면 `422 VALIDATION_ERROR` (모든 요청 모델이 `extra="forbid"`).
- 시각은 ISO 8601, UTC (`2026-12-08T03:21:00Z`).
- 매장은 외부에 내부 정수 id 대신 `public_id`(UUID 문자열)로만 노출한다.
- 공통 타입:

```jsonc
// StoreRef
{ "public_id": "01a2512b-2d78-76fe-89fc-2fe1b5d4cf7b", "name": "데모 카페" }
```

## 2. 인증 방식

| 방식 | 대상 | 전달 | 비고 |
|---|---|---|---|
| **세션 쿠키** | 소비자, 점주 | `sst_session` (http) / `__Host-sst_session` (https) HttpOnly 쿠키 | 카카오 로그인 시 발급. 60일 슬라이딩, 최대 180일 |
| **기기 키** | 매장 기기 (POS·태블릿) | `X-Store-Key: sk_live_...` 헤더 | 점주가 `/admin`에서 발급. 서버에는 해시만 저장 |
| **KakaoAK** | 카카오 서버 | `Authorization: KakaoAK <어드민 키>` | 연결 해제 웹훅 전용 |
| 없음 | 누구나 | - | `/api/public/*`, `/api/health` |

**CSRF:** 세션 쿠키로 인증하는 상태 변경 요청(POST 등)은 `Origin` 헤더가 서비스 주소와 같아야 한다. 다르거나 없으면 `403 CSRF_REJECTED`.
- 예외: `X-Store-Key` 헤더가 있는 `/api/store/*` 요청, `/api/auth/kakao/unlink-webhook`
- 브라우저는 `Origin`을 자동으로 붙인다. curl 등으로 테스트할 때는 `-H "Origin: <서비스 주소>"`를 직접 넣어야 한다.

## 3. 에러

모든 에러는 같은 형식이다.

```json
{ "error": { "code": "TOKEN_EXPIRED", "message": "Token has expired" } }
```

`message`는 디버깅용 영문이다. 화면 문구는 `code`로 분기한다.

| code | HTTP | 의미 |
|---|---|---|
| `UNAUTHORIZED` | 401 | 로그인 필요 (세션 없음/만료) |
| `STORE_KEY_INVALID` | 401 | 기기 키 없음·무효·폐기 (세 경우를 구분하지 않음) |
| `CSRF_REJECTED` | 403 | Origin 불일치 |
| `NOT_FOUND` | 404 | 경로 없음, 또는 내가 멤버가 아닌 매장 (존재 여부 숨김) |
| `TOKEN_INVALID` | 404 | 없는 QR 토큰, 또는 다른 매장의 토큰 id |
| `TOKEN_USED` | 409 | 다른 사람이 이미 사용한 QR |
| `TOKEN_EXPIRED` | 410 | 만료된 QR |
| `VALIDATION_ERROR` | 422 | 입력 형식 오류 (`message`에 위치 표시, 예: `Invalid request: body.reason`) |
| `COOLDOWN` | 429 | 같은 매장 재적립 대기 시간. `Retry-After`(초) 포함 |
| `MANUAL_DISABLED` | 403 | 점주가 수동 발급을 꺼 둔 매장 |
| `USER_NOT_FOUND` | 404 | 점주 변경 대상이 없는 회원이거나 탈퇴한 회원 |
| `RATE_LIMITED` | 429 | 요청 과다 (QR 발급 상한, nginx 제한). `Retry-After`(초) 포함 |
| `METHOD_NOT_ALLOWED` | 405 | 허용되지 않은 메서드 |
| `INTERNAL_ERROR` | 500 | 서버 오류 |

카카오 로그인/콜백은 브라우저 페이지 이동이라 JSON 대신 `302 /?login_error=<code>`로 보낸다.

| login_error | 의미 |
|---|---|
| `OAUTH_STATE_INVALID` | 로그인 state 없음·불일치·만료 (10분 넘게 걸렸거나 다른 탭) |
| `KAKAO_LOGIN_FAILED` | 카카오 토큰/프로필 조회 실패 |
| `KAKAO_NOT_CONFIGURED` | 서버에 카카오 키 미설정 |

## 4. 엔드포인트 요약

| Method | Path | 인증 | 설명 |
|---|---|---|---|
| POST | `/api/store/qr-tokens?state=auto\|manual` | 기기 키 | 일회용 QR 발급 |
| GET | `/api/store/qr-tokens/{id}` | 기기 키 | QR 상태 조회 (적립 완료 폴링) |
| GET | `/api/auth/kakao/login?next=` | - | 카카오 로그인 시작 (302) |
| GET | `/api/auth/kakao/callback` | - | 카카오 로그인 콜백 (302) |
| GET | `/api/auth/me` | 세션 | 내 정보 |
| POST | `/api/auth/logout` | 세션(선택) | 로그아웃 |
| POST | `/api/me/withdraw` | 세션 | 회원 탈퇴 |
| POST | `/api/stamps/claim` | 세션 | QR로 적립 |
| GET | `/api/me/stamp-cards` | 세션 | 내 스탬프 카드 |
| GET | `/api/me/coupons` | 세션 | 내 쿠폰 |
| GET | `/api/public/qr/{token}` | - | QR 미리보기 |
| GET | `/api/public/promotions` | - | 행사 매장 |
| GET | `/api/health` | - | 헬스 체크 |
| GET | `/api/admin/stores` | 세션 | 내가 멤버인 매장 |
| GET | `/api/admin/stores/{public_id}/keys` | 세션+owner | 기기 키 목록 |
| POST | `/api/admin/stores/{public_id}/keys` | 세션+owner | 기기 키 발급 |
| POST | `/api/admin/stores/{public_id}/keys/{key_id}/revoke` | 세션+owner | 기기 키 폐기 |
| POST | `/api/admin/stores/{public_id}/qr-tokens` | 세션+owner | 수동 QR 발급 |
| GET | `/api/admin/stores/{public_id}/qr-tokens` | 세션+owner | 발급 기록 |
| GET | `/api/admin/stores/{public_id}/qr-tokens/{id}` | 세션+owner | 수동 QR 상태 조회 |
| GET | `/api/admin/stores/{public_id}/settings` | 세션+owner | 매장 설정 조회 |
| PATCH | `/api/admin/stores/{public_id}/settings` | 세션+owner | 매장 이름·목표·쿨타임·수동 발급 변경 |
| POST | `/api/admin/stores/{public_id}/transfer` | 세션+owner | 점주 변경 |
| GET | `/api/admin/stores/{public_id}/stats?days=` | 세션+owner | 발급·적립 통계 |
| GET | `/api/auth/dev/status` | - | 개발용 로그인 사용 가능 여부 (dev 전용) |
| POST | `/api/auth/dev/login` | - | 개발용 로그인 (dev 전용) |
| GET/POST | `/api/auth/kakao/unlink-webhook` | KakaoAK | 카카오 연결 해제 웹훅 |

---

## 5. 매장 기기 API `/api/store`

매장 기기(POS·태블릿·`/store` 화면)가 `X-Store-Key`로 호출한다. 키가 없거나 무효·폐기면 `401 STORE_KEY_INVALID`.

### POST `/api/store/qr-tokens?state=auto|manual`

결제 1건마다 일회용 QR을 발급한다. 응답의 `url`을 QR로 띄운다.

**Query**
| 이름 | 필수 | 값 |
|---|---|---|
| `state` | 필수 | `auto` (결제 흐름에서 자동 발급) / `manual` (직원이 수동 발급) |

**Body**
| 필드 | 타입 | 기본값 | 규칙 |
|---|---|---|---|
| `type` | string | `"accumulate"` | 현재 `accumulate`만 (추후 `redeem`) |
| `count` | int | `1` | 현재 1만 허용 |
| `reason` | string | 없음 | `manual`이면 **필수**(앞뒤 공백 제거 후 1~200자), `auto`이면 **보내면 안 됨** |

```bash
curl -X POST "$BASE/api/store/qr-tokens?state=auto" \
  -H "X-Store-Key: $STORE_KEY" -H "Content-Type: application/json" -d '{}'

curl -X POST "$BASE/api/store/qr-tokens?state=manual" \
  -H "X-Store-Key: $STORE_KEY" -H "Content-Type: application/json" \
  -d '{"reason":"card terminal down"}'
```

**201**
```json
{
  "id": "0193a1b2-...",
  "url": "https://example.com/c/Xy3...43자",
  "expires_at": "2026-12-08T03:26:00Z",
  "ttl_seconds": 300,
  "state": "auto"
}
```
- `id`: 상태 조회용 id. QR에 들어가는 토큰과 다르다.
- `url`: `PUBLIC_BASE_URL/c/<token>`. 토큰 원문은 이 응답에서만 나오고 서버에는 해시만 남는다.
- `ttl_seconds`: 카운트다운은 이 값을 응답 받은 시점부터 센다 (기기 시계 오차 회피). 기본 300초.

**에러**
- `422 VALIDATION_ERROR`: `state` 없음/잘못된 값, `manual`인데 `reason` 없음, `auto`인데 `reason` 있음
- `403 MANUAL_DISABLED`: 점주가 수동 발급을 꺼 둠 (`state=manual`만 해당)
- `429 RATE_LIMITED`: 매장당 시간당 발급 상한 초과 (기본 120개/시간, `Retry-After` 포함)

### GET `/api/store/qr-tokens/{id}`

발급한 QR이 적립됐는지 확인한다. 기기 화면이 2초 간격 정도로 폴링해 "적립 완료"를 띄운다.

**200**
```json
{ "id": "0193a1b2-...", "status": "claimed", "claimed_at": "2026-12-08T03:22:10Z" }
```
- `status`: `issued` (대기) / `claimed` (적립됨) / `expired` (만료)

**에러:** `404 TOKEN_INVALID`: 없는 id 또는 다른 매장의 id (구분하지 않음)

---

## 6. 소비자 API

### GET `/api/auth/kakao/login?next=<경로>`

브라우저를 이 주소로 **이동**시킨다 (fetch 아님). 카카오 인가 페이지로 302.

- `next`: 로그인 후 돌아올 같은 사이트 내 경로 (예: `/c/<token>`). 외부 주소·`//`로 시작하는 값 등은 무시하고 `/`로 돌아온다.
- 서버가 1회용 state를 서명 쿠키로 저장한다 (10분 유효).
- 카카오 키 미설정이면 `302 /?login_error=KAKAO_NOT_CONFIGURED`.

### GET `/api/auth/kakao/callback`

카카오가 호출한다. 카카오 콘솔의 Redirect URI로 등록하는 주소.

- 성공: 유저 생성/조회 → 세션 쿠키 발급 → `next`로 302
- 사용자가 동의 취소: 로그인 없이 `next`로 302
- 실패: `302 /?login_error=<code>` (§3 표)

### GET `/api/auth/me`

**200** `{ "id": "0193...", "nickname": "홍길동" }` (`nickname`은 카카오 동의 안 했으면 `null`)
**401** `UNAUTHORIZED`: 비로그인. SPA는 이 응답으로 로그인 여부를 판단한다.

### POST `/api/auth/logout`

현재 세션을 폐기하고 쿠키를 지운다. 로그인 안 한 상태여도 항상 **204**.

### POST `/api/me/withdraw`

회원 탈퇴. **되돌릴 수 없다.**

**Body** `{ "confirm": true }` (반드시 JSON `true`. `"true"`, `1` 등은 422)

**204** + 세션 쿠키 삭제. 서버에서 일어나는 일:
- 모든 세션 폐기, 카카오 연결 끊기 (`KAKAO_ADMIN_KEY` 있을 때)
- 카카오 id를 tombstone 값으로 교체, 닉네임 삭제
- 스탬프 카드·쿠폰·매장 멤버십 삭제 (적립 기록은 익명으로 매장 통계에만 남음)
- 같은 카카오 계정으로 다시 로그인하면 **새 계정**, 0개부터 시작

### POST `/api/stamps/claim`

QR 토큰으로 적립한다. `/c/:token` 화면이 로그인 확인 후 자동으로 호출한다.

**Body** `{ "token": "<QR url의 마지막 부분>" }` (`^[A-Za-z0-9_-]{16,128}$`)

**200**
```json
{
  "store": { "public_id": "01a2512b-...", "name": "데모 카페" },
  "count": 0,
  "goal": 3,
  "coupon_issued": true
}
```
- 적립 1회 = 스탬프 1개.
- `count`는 **쿠폰 발급으로 차감한 후** 값이다. 예: 목표 3에서 3번째 적립 → `count: 0, coupon_issued: true`.
- **멱등:** 내가 이미 쓴 토큰을 다시 보내면 재적립 없이 200과 현재 카드 상태를 돌려준다 (`coupon_issued: false`). 새로고침·중복 탭에 안전.

**에러**
| HTTP | code | 상황 |
|---|---|---|
| 401 | `UNAUTHORIZED` | 비로그인 → 카카오 로그인으로 보낸 뒤 다시 claim |
| 404 | `TOKEN_INVALID` | 없는 토큰 |
| 409 | `TOKEN_USED` | 다른 사람이 이미 사용 |
| 410 | `TOKEN_EXPIRED` | 만료 → 점원에게 새 QR 요청 |
| 429 | `COOLDOWN` | 같은 매장 재적립 대기 중. `Retry-After` 초. **토큰은 소비되지 않음** (대기 후 같은 QR로 재시도 가능, 단 만료 전까지) |

### GET `/api/me/stamp-cards`

**200** (최근 적립 순)
```json
[
  { "store": { "public_id": "...", "name": "데모 카페" }, "count": 2, "goal": 3, "reward_text": "아메리카노 1잔" }
]
```

### GET `/api/me/coupons`

**200** (최신 발급 순)
```json
[
  { "id": "0193...", "store": { "public_id": "...", "name": "데모 카페" }, "status": "active", "issued_at": "2026-12-08T03:22:10Z" }
]
```
- `status`: `active` / `used` / `expired`. 쿠폰 사용 처리 API는 아직 없다 (§12).

---

## 7. 공개 API `/api/public`

### GET `/api/public/qr/{token}`

로그인 전에 "OO카페 스탬프 적립" 문구를 보여주기 위한 미리보기. 토큰을 소비하지 않는다.

**200** (항상 200, 결과는 본문으로)
```json
{ "store": { "public_id": "...", "name": "데모 카페" }, "valid": true, "reason": null }
```
```json
{ "store": null, "valid": false, "reason": "TOKEN_EXPIRED" }
```
- `reason`: `TOKEN_INVALID` / `TOKEN_EXPIRED` / `TOKEN_USED`
- 유효한 토큰일 때만 매장 정보를 준다 (쓰인/만료된 토큰으로 매장을 알아낼 수 없음).

### GET `/api/public/promotions`

**200** `[{ "store": StoreRef, "promo_text": "이번 주 2배 적립" }]` (행사 지정 매장, 등록 순)

### GET `/api/health`

**200** `{ "status": "ok" }`

---

## 8. 점주 API `/api/admin`

세션 쿠키로 인증한다. `{public_id}`가 붙은 경로는 그 매장의 **owner 멤버십**이 필요하다.
- 비로그인: `401 UNAUTHORIZED`
- 내가 owner가 아닌 매장(없는 매장 포함): `404 NOT_FOUND` (존재 여부를 숨김)
- POST는 `Origin` 검사 대상 (§2)

최초 점주 등록은 운영자 스크립트 `add_owner`로만 한다 ([`was/README.md`](was/README.md)). 이후 매장 관리는 점주가 한다. 셀프 가입·업체 등록 API는 없다.

### GET `/api/admin/stores`

**200** `[{ "store": StoreRef, "role": "owner" }]` (내가 멤버인 매장. 없으면 `[]`)
- `role`: `owner` / `staff` (`staff`는 정의만 있고 권한 없음)

### GET `/api/admin/stores/{public_id}/keys`

**200** (최신 순, 폐기된 키 포함)
```json
[
  { "id": "3", "label": "Counter POS", "created_at": "...", "revoked_at": null, "last_used_at": "..." }
]
```
키 원문은 목록에서 절대 나오지 않는다.

### POST `/api/admin/stores/{public_id}/keys`

**Body** `{ "label": "Counter POS" }` (앞뒤 공백 제거 후 1~50자)

**201** `{ "id": "3", "label": "Counter POS", "key": "sk_live_..." }`
- `key`는 **이 응답에서 한 번만** 나온다. 잃어버리면 폐기 후 새로 발급.

### POST `/api/admin/stores/{public_id}/keys/{key_id}/revoke`

**204**. 멱등 (다시 호출해도 204, 처음 폐기 시각 유지). 즉시 효력: 다음 요청부터 그 키는 `401`.
- 다른 매장의 키 id나 없는 id: `404 NOT_FOUND`

### POST `/api/admin/stores/{public_id}/qr-tokens`

점주가 직접 수동 QR을 발급한다 (결제기 장애 등).

**Body** `{ "reason": "card terminal down" }` (필수, 1~200자)

**201** §5 발급 응답과 같다. 항상 `state: "manual"`, 발급자는 로그인한 점주로 기록된다.
- `403 MANUAL_DISABLED`: 수동 발급을 꺼 둔 매장
- `429 RATE_LIMITED`: 기기 발급과 같은 매장당 시간당 상한을 공유

### GET `/api/admin/stores/{public_id}/qr-tokens?limit=50&before=<id>`

발급 기록 (최신 순).

| Query | 기본 | 규칙 |
|---|---|---|
| `limit` | 50 | 1~100 |
| `before` | 없음 | 이전 페이지 마지막 항목의 `id` (다음 페이지). 이 매장에 없는 id면 422 |

**200**
```json
[
  {
    "id": "0193...",
    "state": "manual",
    "reason": "card terminal down",
    "issued_by": { "kind": "user", "label": "boss" },
    "created_at": "2026-12-08T03:21:00Z",
    "status": "claimed",
    "claimed_at": "2026-12-08T03:22:10Z",
    "claimed_by": { "code": "7KQ2MD", "manual_claims_7d": 3, "repeat_warning": true }
  }
]
```
- `issued_by.kind`: `key` (기기 키, `label`=키 이름) / `user` (점주, `label`=닉네임, 없으면 "점주")
- `claimed_by`: 적립한 손님. 적립 전이면 `null`
  - `code`: 매장별 익명 번호. 같은 매장의 같은 손님은 항상 같고, 매장이 다르면 다르다. 닉네임·회원 id는 나오지 않는다
  - `manual_claims_7d`: 이 적립 시점까지 7일 동안 같은 손님이 이 매장에서 받은 수동 적립 수 (이 적립 포함)
  - `repeat_warning`: 수동 적립이면서 `manual_claims_7d`가 3 이상이면 `true`. 표시만 하고 적립을 막지는 않는다

### GET `/api/admin/stores/{public_id}/qr-tokens/{id}`

수동 발급 QR의 적립 여부 폴링. 응답은 §5 상태 조회와 같다. 다른 매장/없는 id는 `404 TOKEN_INVALID`.

### GET · PATCH `/api/admin/stores/{public_id}/settings`

**200** (GET, PATCH 공통)
```json
{ "name": "데모 카페", "stamp_goal": 10, "cooldown_sec": 600, "manual_issue_enabled": true }
```

**Body (PATCH)** 바꿀 항목만 보낸다 (최소 1개, `null` 불가). 즉시 적용되고 멱등이다.

| 항목 | 규칙 | 적용 |
|---|---|---|
| `name` | 앞뒤 공백 제거 후 1~100자 | |
| `stamp_goal` | 정수 1~50 | 모은 스탬프는 그대로. 낮춘 목표를 이미 채운 손님은 **다음 적립 때** 쿠폰을 받는다 |
| `cooldown_sec` | 정수 0~604800 (7일), 0이면 제한 없음 | 이미 대기 중인 손님에게도 적용 |
| `manual_issue_enabled` | boolean | `false`면 매장 기기(`state=manual`)와 점주 화면의 수동 발급이 모두 `403 MANUAL_DISABLED`. 자동 발급은 그대로. 이미 발급된 QR은 만료될 때까지 유효 |

### POST `/api/admin/stores/{public_id}/transfer`

점주 변경. 내 점주 권한을 다른 회원에게 넘긴다.

**Body** `{ "new_owner_id": "0193..." }` (새 점주의 회원 id, `GET /api/auth/me`의 `id`)

**204**
- 넘기는 즉시 나는 이 매장에 접근할 수 없다(`404 NOT_FOUND`). 다른 공동 점주와 기기 키는 그대로다.
- `404 USER_NOT_FOUND`: 없는 회원이거나 탈퇴한 회원. `422`: 자기 자신.

### GET `/api/admin/stores/{public_id}/stats?days=7`

| Query | 기본 | 규칙 |
|---|---|---|
| `days` | 7 | 1~90 (지금부터 `days`×24시간) |

**200**
```json
{
  "days": 7,
  "issued":  { "auto": 120, "manual": 3 },
  "claimed": { "auto": 98,  "manual": 3 },
  "coupons_issued": 12
}
```
- `claimed`는 기간 내 **발급된** QR 중 적립된 수 (`issued`를 넘지 않음)
- `coupons_issued`는 탈퇴로 쿠폰이 삭제되면 함께 줄어든다

---

## 9. 개발 전용 API `/api/auth/dev`

`APP_ENV=dev` + `DEV_LOGIN_ENABLED=true` + (loopback 주소, 또는 `DEV_LOGIN_ALLOW_PRIVATE_NETWORK=true`인 사설 IP)일 때만 존재한다. 그 외(특히 prod, tunnel)에서는 **404**.

### GET `/api/auth/dev/status`
**200** `{ "dev_login": true }`. SPA가 개발용 로그인 버튼을 띄울지 판단한다.

### POST `/api/auth/dev/login`
**Body** `{ "kakao_id": "test-user-1", "nickname": "테스터" }` (`kakao_id` 1~64자, `nickname` 선택·최대 100자)
**200** `{ "id": "...", "nickname": "테스터" }` + 세션 쿠키. 카카오 없이 아무 계정으로나 로그인된다.

---

## 10. 서버 간 API

### GET/POST `/api/auth/kakao/unlink-webhook`

카카오 콘솔의 "연결 해제 웹훅" URL로 등록한다 (공개 https 필요). 사용자가 카카오 쪽에서 앱 연결을 끊으면 카카오가 호출한다.

- 인증: `Authorization: KakaoAK <KAKAO_ADMIN_KEY>`. 키 미설정이거나 불일치면 `401`.
- 파라미터: `app_id`, `user_id`, `referrer_type` (GET 쿼리 또는 POST form)
- 인증되면 항상 **200** (모르는 유저여도). 해당 유저는 `/api/me/withdraw`와 같은 탈퇴 처리.
- OpenAPI 문서에는 표시되지 않는다.

---

## 11. Rate limit

nginx가 클라이언트 IP 기준으로 제한한다. 초과 시 `429 RATE_LIMITED` JSON.

| 경로 | 평균 | 순간 허용(burst) |
|---|---|---|
| `/api/stamps/claim` | 20회/분 | 10 |
| `/api/public/qr/` | 30회/분 | 10 |
| `/api/auth/` (로그인·콜백·로그아웃·dev 로그인) | 20회/분 | 10 |
| `/api/auth/me`, `/api/auth/dev/status` | 10회/초 | 40 |
| `/api/store/` | 5회/초 | 20 |
| `/api/admin/`, 기타 `/api/` | 10회/초 | 40 |
| `/api/auth/kakao/unlink-webhook` | 30회/초 | 60 |

이와 별도로 서버가 매장당 QR 발급을 시간당 `QR_ISSUE_LIMIT_PER_HOUR`(기본 120)개로 제한한다.

---

## 12. 예정 API

아직 없음. 설계 방향만 정해져 있다 (PROGRESS.md "다음 후보").

| API | 내용 |
|---|---|
| `POST /api/pos/v1/qr-tokens` | POS/키오스크 연동. 단말 서명 + `order_ref`(매장 내 UNIQUE)로 결제 1건당 QR 1개 보장, 항상 `state=auto` |
| 쿠폰 사용 | 고객 화면의 일회용 코드를 점원이 확인하는 역방향 방식 |
| 직원 관리 | owner가 `staff` 초대·권한 관리 |
| 매장 설정 추가 | 보상·행사 문구 수정 |
| 업체 등록 | 화면에서 업체 신청 → 운영자 승인 (현재는 `add_owner` 스크립트) |
