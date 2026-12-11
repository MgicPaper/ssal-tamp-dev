# ssal-tamp 아키텍처 (데모 v0)

> 목표: **"QR 한 번 찍으면 끝"**. 태블릿·PIN·전화번호 입력 없이 일회용 QR로 자동 적립.
> 기존 `worckflow.md`의 PIN 방식은 **일회용 QR 토큰 방식으로 대체**한다.

---

## 1. 전체 구성

```
+--------------------------+        +-------------------------------------------+
|  Store Client (데모)      |        |  Customer Client (React SPA, 모바일 웹)     |
|  - /store 데모 페이지      |        |  - /c/:token   적립 처리 화면               |
|  - 결제마다 QR 발급/표시    |        |  - /           내 스탬프 / 행사 매장          |
|  - 적립 완료 폴링          |        |  - /login      카카오 로그인 진입             |
+------------+-------------+        +---------------------+---------------------+
             | X-Store-Key (HTTPS)                        | HttpOnly 세션 쿠키 (HTTPS)
             v                                            v
+-------------------------------------------------------------------------------+
|                Nginx / Cloudflare  (같은 도메인: /  → SPA, /api → FastAPI)        |
|                TLS 종료, rate limit, 보안 헤더                                    |
+---------------------------------------+---------------------------------------+
                                        v
+-------------------------------------------------------------------------------+
|                               FastAPI (was/)                                   |
|  [Routers]                                                                    |
|   /api/store/*    : 업체용 — QR 토큰 발급, 토큰 상태 조회      (업체 키 인증)      |
|   /api/auth/*     : 카카오 로그인/콜백, 로그아웃, me          (세션 쿠키)        |
|   /api/stamps/*   : 적립(claim)                              (세션 쿠키)        |
|   /api/me/*       : 내 스탬프 카드 / 쿠폰                      (세션 쿠키)        |
|   /api/public/*   : 행사 매장, QR 미리보기                     (공개)             |
|  [Services]                                                                   |
|   QrTokenService    : 토큰 생성(난수) / 해시 저장 / 원자적 소비                     |
|   KakaoAuthService  : code → token 교환, kakao_id 조회 (카카오 토큰은 저장 안 함)    |
|   StampPolicyService: 쿨타임, 목표 달성 시 쿠폰 발급                                |
|  [Data] SQLAlchemy 2.x (async) + Pydantic v2                                  |
+---------------------+-----------------------------------+---------------------+
                      v                                   v
               +-------------+                    +------------------+
               |   MySQL     |                    | Kakao OAuth      |
               +-------------+                    +------------------+
```

- **SPA와 API는 같은 도메인**(`/`, `/api`)으로 서빙 → 쿠키를 `SameSite=Lax`로 쓸 수 있고 CORS 설정이 필요 없음.
- 데모 단계에서 Redis는 생략. 토큰은 MySQL 테이블 + 만료 시각으로 충분 (만료분은 주기적 삭제).

---

## 2. 핵심 플로우

### 2-1. QR 발급 (업체 → 서버)

```
Store Client                         FastAPI                         MySQL
    | POST /api/store/qr-tokens         |                               |
    | X-Store-Key: sk_live_xxx          |                               |
    | {"type":"accumulate","count":1}   |                               |
    |---------------------------------->| 키 검증(해시 비교) → store 확정   |
    |                                   | token = secrets.token_urlsafe(32)
    |                                   | INSERT qr_tokens(sha256(token), store_id, expires_at=now+5m)
    |<----------------------------------|                               |
    | {"id":..., "url":"https://도메인/c/<token>", "expires_at":...}      |
    | → 화면에 QR 렌더링, GET /api/store/qr-tokens/{id} 폴링 → "적립 완료" 표시
```

### 2-2. 적립 (소비자)

```
Phone                         SPA(/c/:token)                FastAPI                  Kakao
 | QR 스캔 → /c/<token>           |                            |                        |
 |------------------------------>| GET /api/auth/me           |                        |
 |                               |--------------------------->|                        |
 |                               |  401 (비회원)               |                        |
 |                               | location = /api/auth/kakao/login?next=/c/<token>    |
 |                               |--------------------------->| state 생성 → 쿠키 저장    |
 |<----------------------------------------- 302 kauth.kakao.com/authorize?state=...   |
 |---------------------------------------------------------------------------------->|
 |<-------------------------------------------- 302 /api/auth/kakao/callback?code&state
 |---------------------------------------------------------->| state 검증              |
 |                                                           | code→token 교환 ------->|
 |                                                           | kakao_id 조회 --------->|
 |                                                           | users upsert, 세션 쿠키 발급
 |<---------------------------------------- 302 next(=/c/<token>, 화이트리스트 검증)     |
 |------------------------------>| GET /api/auth/me → 200     |                        |
 |                               | POST /api/stamps/claim {token}                      |
 |                               |--------------------------->| 트랜잭션:               |
 |                               |                            |  1) UPDATE qr_tokens SET used_by, used_at
 |                               |                            |     WHERE hash=? AND used_at IS NULL
 |                               |                            |       AND expires_at > NOW()   (rowcount==1?)
 |                               |                            |  2) 쿨타임 검사           |
 |                               |                            |  3) stamp_logs INSERT, stamp_cards +1
 |                               |                            |  4) 목표 도달 시 coupons INSERT
 |                               |<---------------------------| {store, count, goal, coupon?}
 |  "OO카페 스탬프 4/10 적립 완료!" |                            |                        |
```

이미 로그인된 재방문 고객은 **스캔 → 1초 내 적립 완료** (로그인 단계 전부 생략).

### 2-3. 도메인 직접 접속

- 비로그인: 행사 매장 목록(`GET /api/public/promotions`) + 카카오 로그인 버튼
- 로그인: 매장별 스탬프 카드(`GET /api/me/stamp-cards`), 쿠폰함(`GET /api/me/coupons`) + 행사 매장

---

## 3. API 목록

| Method | Path | 인증 | 설명 |
|---|---|---|---|
| POST | `/api/store/qr-tokens` | 업체 키 | 일회용 QR 토큰 발급 (`type`: `accumulate`, 추후 `redeem`) |
| GET  | `/api/store/qr-tokens/{id}` | 업체 키 | 토큰 상태(`issued`/`claimed`/`expired`) — POS 화면 피드백용 |
| GET  | `/api/auth/kakao/login?next=` | - | state 생성 후 카카오 인가 페이지로 302 |
| GET  | `/api/auth/kakao/callback` | - | state 검증, 유저 upsert, 세션 쿠키 발급, `next`로 302 |
| GET  | `/api/auth/me` | 세션 | 로그인 여부/프로필 |
| POST | `/api/auth/logout` | 세션 | 쿠키 삭제 + 세션 폐기 |
| GET  | `/api/public/qr/{token}` | - | 토큰 미리보기: 매장명·유효 여부만 (로그인 전 "OO카페 적립" 문구 표시용) |
| POST | `/api/stamps/claim` | 세션 | 토큰 소비 + 적립 (body에 token) |
| GET  | `/api/me/stamp-cards` | 세션 | 매장별 스탬프 개수/목표 |
| GET  | `/api/me/coupons` | 세션 | 보유 쿠폰 |
| GET  | `/api/public/promotions` | - | 행사중 매장(광고) |

### 3-1. API 계약 (프론트/백엔드 공통 기준)

공통: JSON, 시각은 ISO 8601(UTC), 외부 노출 매장 ID는 `public_id`.
`StoreRef = {"public_id": str, "name": str}`

| 엔드포인트 | 성공 응답 |
|---|---|
| `POST /api/store/qr-tokens?state=auto\|manual` body `{"type":"accumulate","count":1,"reason"?: str}` | `201 {"id": str, "url": str, "expires_at": str, "ttl_seconds": int, "state": "auto"\|"manual"}` |
| `GET /api/store/qr-tokens/{id}` | `200 {"id": str, "status": "issued"\|"claimed"\|"expired", "claimed_at": str\|null}` |
| `GET /api/auth/me` | `200 {"id": str, "nickname": str\|null}` / 비로그인 `401` |
| `POST /api/auth/logout` | `204` |
| `GET /api/public/qr/{token}` | `200 {"store": StoreRef\|null, "valid": bool, "reason": null\|"TOKEN_INVALID"\|"TOKEN_EXPIRED"\|"TOKEN_USED"}` |
| `POST /api/stamps/claim` body `{"token": str}` | `200 {"store": StoreRef, "count": int, "goal": int, "coupon_issued": bool}` |
| `GET /api/me/stamp-cards` | `200 [{"store": StoreRef, "count": int, "goal": int, "reward_text": str}]` |
| `GET /api/me/coupons` | `200 [{"id": str, "store": StoreRef, "status": "active"\|"used"\|"expired", "issued_at": str}]` |
| `GET /api/public/promotions` | `200 [{"store": StoreRef, "promo_text": str}]` |
| `POST /api/me/withdraw` body `{"confirm": true}` | `204` (회원 탈퇴, 세션 쿠키 삭제) |
| `GET\|POST /api/auth/kakao/unlink-webhook` | 카카오 "연결 해제 웹훅" 수신 (카카오 서버 → 우리 서버, `Authorization: KakaoAK <대표 어드민 키>` 검증, 인증 후엔 항상 200) |
| `GET /api/admin/stores` | `200 [{"store": StoreRef, "role": "owner"\|"staff"}]` (내가 멤버인 매장) |
| `GET /api/admin/stores/{public_id}/keys` | `200 [{"id": str, "label": str, "created_at": str, "revoked_at": str\|null, "last_used_at": str\|null}]` |
| `GET /api/admin/stores/{public_id}/qr-tokens/{id}` | `200 {"id", "status": "issued"\|"claimed"\|"expired", "claimed_at"}` (점주 수동 발급 QR 상태 폴링용). 없는/다른 매장 토큰 id는 `404 TOKEN_INVALID`, 내가 owner가 아닌 매장은 `404 NOT_FOUND` |
| `POST /api/admin/stores/{public_id}/keys` body `{"label": str}` (앞뒤 공백 제거 후 1~50자) | `201 {"id": str, "label": str, "key": str}` (`key`는 이 응답에서 **한 번만** 노출) |
| `POST /api/admin/stores/{public_id}/keys/{id}/revoke` | `204` (멱등) |
| `POST /api/admin/stores/{public_id}/qr-tokens` body `{"reason": str}` | `201` 발급 응답과 동일, 항상 `state: "manual"`, 발급자 = 로그인한 점주 |
| `GET /api/admin/stores/{public_id}/qr-tokens?limit=50&before=<id>` | `200 [{"id", "state", "reason": str\|null, "issued_by": {"kind": "key"\|"user", "label": str}, "created_at", "status", "claimed_at", "claimed_by": {"code": str, "manual_claims_7d": int, "repeat_warning": bool}\|null}]` (최신순 발급 기록) |
| `GET /api/admin/stores/{public_id}/settings` | `200 {"name": str, "stamp_goal": int, "cooldown_sec": int, "manual_issue_enabled": bool}` |
| `PATCH /api/admin/stores/{public_id}/settings` body: 위 4개 중 바꿀 항목만 (최소 1개, `null` 불가) | `200` 전체 설정 (멱등, 즉시 적용). `name` 1~100자, `stamp_goal` 1~50, `cooldown_sec` 0~604800 |
| `POST /api/admin/stores/{public_id}/transfer` body `{"new_owner_id": str}` | `204` 점주 변경 |
| `GET /api/admin/stores/{public_id}/stats?days=7` | `200 {"days": int, "issued": {"auto": int, "manual": int}, "claimed": {"auto": int, "manual": int}, "coupons_issued": int}` |
| `GET /api/auth/dev/status` | `200 {"dev_login": true}`. **dev 전용**, 그 외 404 (SPA가 개발용 로그인 버튼 표시 여부 판단) |
| `POST /api/auth/dev/login` body `{"kakao_id": str, "nickname": str\|null}` | `200 {"id","nickname"}` + 세션 쿠키. **dev 전용**, 그 외 404 |

에러 응답 형식: `{"error": {"code": str, "message": str}}`

| code | HTTP | 의미 |
|---|---|---|
| `UNAUTHORIZED` | 401 | 로그인 필요 |
| `STORE_KEY_INVALID` | 401 | 업체 키 없음/무효/폐기 |
| `TOKEN_INVALID` | 404 | 존재하지 않는 토큰 |
| `TOKEN_EXPIRED` | 410 | 만료된 토큰 |
| `TOKEN_USED` | 409 | 이미 사용된 토큰 |
| `COOLDOWN` | 429 | 같은 매장 재적립 쿨타임 |
| `RATE_LIMITED` | 429 | 요청 과다 |
| `MANUAL_DISABLED` | 403 | 점주가 수동 발급을 꺼 둔 매장의 수동 발급 |
| `USER_NOT_FOUND` | 404 | 점주 변경 대상이 없는 회원이거나 탈퇴한 회원 |
| `VALIDATION_ERROR` | 422 | 입력 형식 오류 |
| `CSRF_REJECTED` | 403 | Origin 불일치 (상태 변경 요청) |
| `OAUTH_STATE_INVALID` | 400 | 로그인 state 없음/불일치/만료 |
| `KAKAO_LOGIN_FAILED` | 502 | 카카오 토큰/프로필 조회 실패 |
| `KAKAO_NOT_CONFIGURED` | 503 | 서버에 카카오 키 미설정 |

카카오 로그인/콜백은 브라우저 페이지 이동이므로 위 3개 코드는 JSON이 아니라 `302 /?login_error=<code>`로 전달한다 (SPA가 배너로 안내).

계약 세부 규칙 (확정):
- **claim 멱등성**: 같은 유저가 이미 자신이 소비한 토큰을 다시 claim하면 재적립 없이 `200`과 현재 카드 상태(`coupon_issued: false`)를 반환한다. 다른 유저가 소비한 토큰이면 `TOKEN_USED`.
- **목표 달성 시 count**: 응답의 `count`는 차감 **후** 값(예: 목표 10에서 10번째 적립 → `count: 0, coupon_issued: true`). 화면은 `coupon_issued`면 꽉 찬 카드 + 쿠폰 발급 연출 후 현재 count를 보여준다.
- **COOLDOWN / RATE_LIMITED**: `Retry-After` 헤더(초)를 포함한다. 쿨타임 거절 시 토큰은 소비되지 않는다.
- **QR 카운트다운**: 클라이언트는 `expires_at` 대신 `ttl_seconds`를 응답 수신 시점부터 세어 시계 오차를 피한다.
- **타 매장/없는 QR id 조회**: `404 TOKEN_INVALID`로 동일하게 응답한다.
- **토큰 문자 집합**: `^[A-Za-z0-9_-]{1,128}$` (token_urlsafe).
- **QR 미리보기**: 유효할 때만 `store`를 노출한다.
- **회원 탈퇴 (I2, B안 확정)**: 탈퇴는 되돌릴 수 없다. 탈퇴 시 해당 유저의 모든 세션 폐기, 카카오 연결 끊기(Admin 키로 unlink API 호출), `kakao_id`를 식별 불가능한 tombstone 값으로 교체, `nickname` 삭제, `deleted_at` 기록, `stamp_cards`·`coupons` 삭제. `stamp_logs`는 개인정보 없는 tombstone 유저에 연결된 채 매장 통계용으로만 남는다. 같은 카카오 계정으로 다시 로그인하면 **새 유저**가 생성되고 0개부터 시작한다. 카카오에서 사용자가 직접 연결을 끊으면(unlink-webhook) 같은 탈퇴 처리를 한다. 탈퇴자가 매장 멤버였다면 `store_members` 행도 삭제한다. 기기 키(`store_keys`)는 사람이 아니라 매장 자산이므로 폐기하지 않고 계속 동작하며, owner가 없어진 매장은 운영자가 `add_owner`로 새 owner를 연결한다. 통계의 `coupons_issued`는 탈퇴로 쿠폰이 삭제되면 함께 줄어든다(허용).
- **QR 발급 기록 (`state`)**: `state` 쿼리는 필수(`auto`\|`manual`), 없거나 다른 값이면 `VALIDATION_ERROR`. `manual`이면 `reason`(앞뒤 공백 제거 후 1~200자) 필수, `auto`이면 `reason`을 보내면 `VALIDATION_ERROR`. 모든 발급은 `qr_tokens`에 `state`, `reason`, `created_at`(발급 시각), 발급 주체(`issued_by_key_id` 기기 키 또는 `issued_by_user_id` 사람), `used_at`(적립 시각)이 남는다. 기기 키로 들어온 `auto`는 "기기가 자동이라고 신고한 발급"이며, 결제 사실이 보장되는 `auto`는 추후 별도 POS API(`order_ref` 매장 내 UNIQUE, 단말 서명)에서만 만든다. `order_ref` 칸은 미리 두고 지금은 NULL.
- **수동 발급 켜기/끄기 (`manual_issue_enabled`)**: 매장별 설정, 기본 켜짐, owner만 변경. 끄면 기기 키와 점주 화면의 수동 발급이 모두 `403 MANUAL_DISABLED`. 발급과 같은 매장 행 잠금 아래에서 확인하므로, 끄기 응답 이후에는 수동 QR이 생기지 않는다. 이미 발급된 QR은 만료 전까지 유효하다. `auto`는 막지 않는다: 기기가 신고한 `auto`는 결제가 검증되지 않으므로, 이를 이용한 우회는 POS API(`order_ref` + 단말 서명)가 있어야 막힌다.
- **매장 설정 변경**: 최초 등록(`add_owner`) 이후의 관리는 owner가 한다. `stamp_goal`을 바꿔도 모은 스탬프는 그대로이고, 낮춘 목표를 이미 채운 고객은 **다음 적립 때** 쿠폰을 1장 받는다(차감은 새 목표 기준). `cooldown_sec`은 마지막 적립 시각에 새 값을 더해 판단하므로 대기 중인 고객에게도 바로 적용된다.
- **점주 변경 (`transfer`)**: 요청한 owner의 멤버십을 지우고 대상 회원을 owner로 등록한다(한 트랜잭션, 대상이 `staff`면 승격). 다른 공동 owner와 기기 키는 그대로다. 대상 회원 행을 잠가 탈퇴와 겹치지 않게 하고, 매장 행도 잠가 한 매장의 이전을 하나씩 처리하며(공동 owner가 동시에 서로에게 넘겨도 owner가 없어지지 않는다), 요청자의 owner 여부는 삭제 시점에 다시 확인한다. 본인에게 넘기면 `VALIDATION_ERROR`. 서버 로그에 매장 id와 전·후 회원 id를 남긴다.
- **적립 고객 표시 (`claimed_by`)**: 점주에게는 닉네임·회원 id 대신 **매장별 익명 번호**(`code`, 6자)만 보여준다. `HMAC(SESSION_SECRET 파생 키, 매장 public_id + user_id)`라서 같은 매장에서는 항상 같고, 다른 매장과는 대조할 수 없다(`SESSION_SECRET`을 바꾸면 번호도 전부 바뀐다). `manual_claims_7d`는 **그 적립 시점까지** 7일 동안 같은 고객이 이 매장에서 받은 수동 적립 수(해당 적립 포함)이고, 수동 적립이면서 3 이상이면 `repeat_warning: true`. 표시만 하고 적립은 막지 않는다. 집계는 번호가 아니라 `user_id` 기준이다. 탈퇴 후 재가입하면 새 유저라 번호와 집계가 새로 시작한다. 실제 회원 확인은 분쟁 시 운영자가 `qr_tokens.used_by`로만 한다.
- **점주/멤버**: `store_members(user_id, store_id, role: owner|staff, created_at)`, PK(user_id, store_id). 점주 등록은 운영자 스크립트로만 한다(셀프 가입 없음). `staff`는 정의만 있고 권한·초대 기능은 없다. `/api/admin/*`은 세션 + 해당 매장 `owner` 멤버십 필요. 멤버가 아닌 매장은 존재 여부를 숨기기 위해 `404 NOT_FOUND`. 본인(멤버) 적립은 막지 않고 기록으로만 남긴다.
- **개발 단계 LAN 테스트**: QR URL은 `PUBLIC_BASE_URL` 기준이다. 휴대폰 테스트 시 `PUBLIC_BASE_URL=http://<PC의 LAN IP>:8080`로 띄운다. 개발용 로그인은 loopback 또는 (명시적 opt-in 시) 사설망 IP에서만 열리며, prod에서는 절대 열리지 않는다.

---

## 4. 데이터 모델

```
users        (id PK, kakao_id UNIQUE, nickname, created_at, deleted_at)
stores       (id PK, public_id UNIQUE, name, stamp_goal, reward_text,
              cooldown_sec, is_promoted, promo_text, created_at)
store_keys   (id PK, store_id FK, key_hash UNIQUE, label, revoked_at, created_at)
qr_tokens    (id PK, token_hash CHAR(64) UNIQUE, store_id FK, type, count,
              expires_at, used_at NULL, used_by NULL FK users, created_at)
stamp_cards  (user_id, store_id, count, updated_at,  PK(user_id, store_id))
stamp_logs   (id PK, user_id, store_id, qr_token_id UNIQUE FK, delta, created_at)
coupons      (id PK, user_id, store_id, status, issued_at, used_at)
sessions     (id PK, user_id, token_hash UNIQUE, expires_at, revoked_at)   -- 선택
store_members(user_id, store_id, role owner|staff, created_at,  PK(user_id, store_id))
```

추가 칼럼 (QR 발급 기록 / 운영):
- `qr_tokens`: `state` auto|manual, `reason`, `issued_by_key_id`, `issued_by_user_id` (둘 중 정확히 하나), `order_ref` (UNIQUE(store_id, order_ref), 지금은 NULL)
- `stores`: `manual_issue_enabled` (기본 true)
- `store_keys`: `label`, `last_used_at` (분당 최대 1회 갱신)
- `coupons.expires_at`, `stamp_cards.last_stamped_at`

보존 기간: 미사용 QR 토큰은 90일 후 정리(`cleanup --token-days`, 발급 기록·통계 기간과 동일), 적립된 토큰은 원장과 연결되어 삭제하지 않음.

- `stamp_logs.qr_token_id UNIQUE` → 원자적 UPDATE가 뚫려도 **DB 레벨에서 중복 적립 이중 차단**.
- `stamp_cards`는 조회용 캐시, `stamp_logs`가 원장(ledger). 같은 트랜잭션에서 갱신.
- 외부 노출 ID는 `public_id`(ULID 등) 사용 → `store=123` 같은 순차 ID 열거 방지.

---

## 5. 보안 검토 (중요도 순)

### 🔴 치명적 — 데모에서도 반드시

1. **QR 발급 엔드포인트 무인증 금지**
   `GET /QR?store=123`이 열려 있으면 누구나 무한 적립 가능 → 서비스 신뢰 즉시 붕괴.
   데모에서도 최소한 **매장별 API 키(`X-Store-Key`, DB에는 해시 저장)** 를 건다. "추후 추가"는 리스크가 큼.
2. **GET → POST 변경**
   토큰 생성은 상태 변경. GET이면 브라우저 프리페치·링크 미리보기·CDN 캐시·액세스 로그·Referer로 토큰이 새거나 중복 생성됨.
3. **토큰은 추측 불가능한 난수 + 단일 사용 + 짧은 만료**
   `secrets.token_urlsafe(32)`(256bit), DB에는 SHA-256 해시만 저장, TTL 5분.
   소비는 **조건부 UPDATE 1문장**(rowcount 확인)으로 처리 → 동시 요청 race condition 차단.
4. **OAuth `state` 검증 + `next` 오픈 리다이렉트 차단**
   `state`는 난수로 만들어 짧은 수명의 HttpOnly 쿠키에 저장 후 콜백에서 비교(CSRF 로그인 방지).
   `next`는 `/`로 시작하는 **상대경로만** 허용(`//evil.com`, `/\evil.com` 거부).
5. **카카오 code 교환은 서버에서만**
   `client_secret`과 카카오 access token은 브라우저에 절대 노출하지 않음. kakao_id만 얻고 카카오 토큰은 저장하지 않음.

### 🟠 높음

6. **세션은 HttpOnly 쿠키** (`Secure; HttpOnly; SameSite=Lax; Path=/`)
   JWT를 localStorage에 두면 XSS 한 번에 탈취됨. 자체 JWT를 쓰더라도 쿠키에 담는다.
   CSRF: SameSite=Lax + 상태 변경은 전부 POST + JSON + `Origin` 헤더 검사.
7. **QR 가로채기(어깨너머 촬영)**
   카운터 QR을 뒤 손님이 먼저 찍으면 그 사람에게 적립됨. 대응:
   - TTL을 짧게, POS에서 `claimed` 상태를 폴링해 **"적립 완료" 즉시 표시** → 점원/손님이 바로 인지
   - (선택) 첫 스캔 시 토큰을 그 브라우저에 **잠금**(`claim_nonce` 쿠키) → 로그인 중에 타인이 가로채지 못함
8. **Rate limit**: `/api/stamps/claim`, `/api/auth/*`, `/api/public/qr/*`에 IP·유저 기준 제한 (Nginx `limit_req` 또는 slowapi).
9. **쿨타임 정책**: 같은 유저·같은 매장 N분 내 재적립 차단 (`stores.cooldown_sec`). 업체 키 유출 시 피해 상한선 역할.
10. **업체 키 관리**: 키 폐기(`revoked_at`) 가능해야 하고, 발급 로그 남김. 매장당 시간당 발급량 상한.

### 🟡 중간

11. 보안 헤더: `Content-Security-Policy`, `X-Content-Type-Options`, `Referrer-Policy: no-referrer`(토큰 URL Referer 유출 방지), HSTS.
12. 토큰을 로그에 남기지 않기 — Nginx 액세스 로그에서 `/c/` 경로 마스킹.
13. 개인정보: 카카오 동의항목은 **최소(닉네임만, 또는 아무것도 없이 ID만)**. 회원탈퇴·카카오 연결끊기 웹훅 처리 필요.

---

## 6. 편의성 / 접근성 개선 제안

| 제안 | 이유 |
|---|---|
| **로그인 세션 길게 (30~90일, 슬라이딩)** | "초경량"의 핵심은 재방문 시 로그인 화면이 아예 안 뜨는 것 |
| **로그인 전 `/api/public/qr/{token}` 미리보기** | "OO카페 스탬프 적립 – 카카오로 1초 로그인" 문구로 이탈 감소 |
| **QR URL을 짧게** (`https://도메인/c/<token>`) | QR 밀도가 낮아져 저화질 카메라/먼 거리에서도 인식 잘 됨. `store`, `type`은 토큰에 묶고 URL에서 제거 |
| **카카오톡 인앱 브라우저 고려** | 카톡 QR 스캐너로 찍으면 인앱 브라우저 → 카카오 로그인 거의 자동. 기본 카메라 앱 사용자는 외부 브라우저라 세션이 분리될 수 있음 |
| **PWA (홈 화면 추가)** | 앱 설치 없이 스탬프 보드 바로 열기 |
| **결과 화면 접근성** | 큰 글자·고대비, 적립 결과를 `aria-live`로 낭독, 색만으로 상태 구분 금지, 햅틱(`navigator.vibrate`) |
| **실패 메시지를 구체적으로** | "만료된 QR이에요. 점원에게 새 QR을 요청해주세요" / "이미 적립된 QR이에요" 등 |
| **QR 인식 실패 대비 6자리 수동 코드** (선택) | 카메라 고장·저시력 사용자 대비. 단, 짧은 코드는 brute-force 대상이므로 TTL·rate limit 필수 |
| **쿠폰 사용은 역방향으로** (추후) | 쿠폰 사용 시 고객 화면에 일회용 코드 → 점원이 확인/스캔. 고객이 혼자 "사용" 누르는 방식은 부정 사용 위험 |

---

## 7. 디렉터리 구조 제안

```
ssal-tamp/
├─ was/                       # FastAPI (기존 폴더 유지)
│  └─ src/ssal_tamp/
│     ├─ main.py              # app 생성, 라우터 등록, 보안 미들웨어
│     ├─ core/                # config(pydantic-settings), db, security(해시/세션), rate limit
│     ├─ auth/                # router, kakao_service, session
│     ├─ store/               # router(qr-tokens), store_key 인증 dependency
│     ├─ customer/            # router(claim, me/*), stamp_policy_service
│     ├─ public/              # promotions, qr preview
│     └─ models/ schemas/     # SQLAlchemy 모델, Pydantic 스키마
├─ page/                      # React (Vite) — 고객 SPA + /store 데모 페이지
└─ deploy/                    # nginx.conf, docker-compose (mysql, was, nginx)
```

> 참고: `was/pyproject.toml`의 `src/` 아래가 현재 `auth/customer/store`로 바로 있는데, uv_build는 `src/ssal_tamp/` 패키지를 기대하므로 한 단계 감싸야 `ssal-tamp` 스크립트가 동작한다.

---

## 8. 데모 이후 (POS/키오스크 연동 시)

- 업체 키 → 기기별 키 / mTLS / OAuth client credentials로 강화
- POS 연동 시 결제 금액·주문번호를 토큰에 묶어 "결제 1건 = 토큰 1개" 보장 (`qr_tokens.order_ref UNIQUE`)
- 토큰 저장소를 Redis로 이전 (TTL 자동 만료, 높은 QPS)
- 업체용 관리자 페이지 (적립 통계, 행사 등록)
