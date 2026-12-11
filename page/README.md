# ssal-tamp web

Customer SPA (`/`, `/c/:token`), store device demo page (`/store`) and owner admin (`/admin`). Vite + React + TypeScript.
Coded against the API contract in `../ARCHITECTURE.md` section 3-1.

```sh
npm install
npm run dev          # real mode: /api is proxied to http://localhost:8000
npm run dev:mock     # mock mode (same as VITE_MOCK=1 npm run dev)
npm run build        # tsc -b && vite build
npm run typecheck
npm run lint
```

## Mock mode (`VITE_MOCK=1`)

An in-memory fake API (`src/api/mock.ts`) implements every endpoint. State resets on reload.
The mock is tree-shaken out of normal builds.

- Login: the Kakao button logs in in-memory (no page reload). Reloading logs you out.
- Special claim tokens, open `/c/<token>`:
  - `invalid` / `expired`: preview `valid:false` with that reason
  - `used`: consumed by another user, so `TOKEN_USED` even after login
  - `reclaim`: already consumed by you. The preview says `TOKEN_USED`; log in and the idempotent claim returns 200 with the current card
  - `cooldown` / `ratelimit`: claim fails with `Retry-After` 600 s / 30 s, shown as "10분 후" / "30초 후 다시 시도해주세요"
  - `badinput` / `csrf`: `VALIDATION_ERROR` / `CSRF_REJECTED`
  - `goal`: completes the card, `coupon_issued: true` with post-reset `count: 0`; shows the full card, the coupon, then the new card
  - anything else in `[A-Za-z0-9_-]`: valid one-time token for "데모 카페"
- `/store`: any non-empty key works; `invalid` returns `STORE_KEY_INVALID`, `short` issues a 20 s QR to demo expiry.
  The countdown runs from `ttl_seconds` on a monotonic clock, not from `expires_at`.
  The "(모의) 손님이 스캔한 것으로 처리" button marks the QR as claimed so polling shows "적립 완료".
  Choose 자동 or 수동 (사유 required); the choice is remembered in memory until reload.
- `/admin`: go there from the home "매장관리" button or open `/admin` and log in.
  - Owner: the Kakao button ("데모 손님") owns two stores, with device keys, 64 + 6 issuance records
    (both states, "더 보기" on the first store) and stats.
  - Non-owner: any dev login ("테스트 손님 A") has an empty list and sees their own id to copy.
  - 404: "(모의) 이 매장 권한 해제" drops the membership; the next request (open another tab such as
    발급 기록) returns to the list with "접근 권한이 없는 매장".
  - A key created here works on `/store` (client-side navigation only) and fails there once revoked.
  - 수동 QR 발급 with the reason `short` issues a 20 s QR to demo expiry.

- Users: data is per user. The Kakao button logs in the seeded "데모 손님" (3 + 7 stamps).
- Dev login: shown on `/` and `/c/:token` because the mock's `GET /api/auth/dev/status` answers
  `{"dev_login": true}`. Add `?mock_dev_login=0` to any URL to model the 404 (panel hidden).
  Presets "테스트 손님 A/B/C" use `kakao_id` `dev-tester-a/b/c`; a typed nickname maps to a stable
  `dev-name-<hash>` id. Each starts from zero.
- 회원 탈퇴 (home, logged in): confirmation with a required checkbox; on 204 the user is deleted and a
  new login starts from zero.

## Dev login and LAN testing (real mode)

At startup the SPA calls `GET /api/auth/dev/status` once. Only `200 {"dev_login": true}` shows the
"개발용 로그인" panel, which POSTs `/api/auth/dev/login` and then continues the same flow (on `/c/:token`
it claims). Any other answer (404 on non-dev servers) hides it silently. All URLs are relative; the
`/store` QR renders exactly the `url` the server returns (built from `PUBLIC_BASE_URL`), so phone tests
work through `http://<LAN IP>:8080` without SPA changes. `localhost` appears only in `vite.config.ts`
as the dev-server proxy target.

## Security notes

- No auth state in `localStorage` (enforced by an ESLint rule). Session is the backend's HttpOnly cookie;
  every fetch is same-origin with `credentials: "same-origin"`.
- The store key is kept in React state only and is never persisted.
- A newly created device key is held in component state until closed and is never persisted.
- `<meta name="referrer" content="no-referrer">` keeps `/c/<token>` out of Referer headers.
