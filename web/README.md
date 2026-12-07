# ssal-tamp web

Customer SPA (`/`, `/c/:token`) and store demo page (`/store`). Vite + React + TypeScript.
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

## Security notes

- No auth state in `localStorage` (enforced by an ESLint rule). Session is the backend's HttpOnly cookie;
  every fetch is same-origin with `credentials: "same-origin"`.
- The store key is kept in React state only and is never persisted.
- `<meta name="referrer" content="no-referrer">` keeps `/c/<token>` out of Referer headers.
