// In-app fake implementation of the API contract (ARCHITECTURE.md 3-1),
// enabled with VITE_MOCK=1. State lives in memory only and resets on reload.
//
// Special claim tokens (use them as /c/<token>):
//   invalid   -> TOKEN_INVALID (preview valid:false, claim 404)
//   expired   -> TOKEN_EXPIRED (preview valid:false, claim 410)
//   used      -> TOKEN_USED    (preview valid:false, claim 409)
//   used      -> consumed by *another* user: claim 409 TOKEN_USED
//   reclaim   -> already consumed by *this* user: preview TOKEN_USED, claim 200
//                with the current card and coupon_issued:false (idempotent)
//   cooldown  -> preview valid, claim 429 COOLDOWN, Retry-After: 600 (token not consumed)
//   ratelimit -> preview valid, claim 429 RATE_LIMITED, Retry-After: 30
//   badinput  -> preview valid, claim 422 VALIDATION_ERROR
//   csrf      -> preview valid, claim 403 CSRF_REJECTED
//   goal      -> preview valid, claim completes the card: coupon issued, count
//                returned post-reset (0)
//   anything else -> valid, one-time token for "데모 카페"
// Re-claiming any token this user already consumed is idempotent (200).
// Store keys: any non-empty key works; "invalid" -> STORE_KEY_INVALID,
// "short" -> 20 s TTL so expiry can be demoed.
//
// Users: data is per user. The Kakao button logs in the seeded "데모 손님"
// (3 + 7 stamps). Dev login (`POST /api/auth/dev/login`) creates/reuses a user
// per kakao_id starting from zero. `GET /api/auth/dev/status` answers 200
// {"dev_login": true}; open any page with `?mock_dev_login=0` to get the 404
// (dev login hidden). Withdraw deletes the user; logging in again starts at 0.

import {
  ApiError,
  type Api,
  type ClaimResult,
  type Coupon,
  type ErrorCode,
  type Me,
  type QrPreview,
  type StoreRef,
} from "./types";

const STORES: Record<string, StoreRef & { goal: number; reward_text: string; promo_text: string | null }> = {
  demo: { public_id: "01JDEMOCAFE0000000000000000", name: "데모 카페", goal: 10, reward_text: "아메리카노 1잔 무료", promo_text: "스탬프 2배 적립 이벤트 진행 중" },
  bakery: { public_id: "01JDEMOBAKERY00000000000000", name: "밀가루 베이커리", goal: 8, reward_text: "식빵 1개 무료", promo_text: "첫 방문 스탬프 +1" },
  tea: { public_id: "01JDEMOTEA000000000000000000", name: "찻잎 다방", goal: 12, reward_text: "음료 1잔 무료", promo_text: null },
};

const ERROR_STATUS: Record<ErrorCode, number> = {
  UNAUTHORIZED: 401,
  STORE_KEY_INVALID: 401,
  TOKEN_INVALID: 404,
  TOKEN_EXPIRED: 410,
  TOKEN_USED: 409,
  COOLDOWN: 429,
  RATE_LIMITED: 429,
  VALIDATION_ERROR: 422,
  CSRF_REJECTED: 403,
  OAUTH_STATE_INVALID: 400,
  KAKAO_LOGIN_FAILED: 502,
  KAKAO_NOT_CONFIGURED: 503,
  NETWORK: 0,
  UNKNOWN: 500,
};

function fail(code: ErrorCode, message: string = code, retryAfterSec: number | null = null): never {
  throw new ApiError(ERROR_STATUS[code], code, message, retryAfterSec);
}

function delay<T>(value: () => T, signal?: AbortSignal, ms = 250): Promise<T> {
  return new Promise((resolve, reject) => {
    const t = setTimeout(() => {
      try {
        resolve(value());
      } catch (e) {
        reject(e);
      }
    }, ms);
    signal?.addEventListener("abort", () => {
      clearTimeout(t);
      reject(new DOMException("Aborted", "AbortError"));
    });
  });
}

function randomToken(bytes = 32): string {
  const buf = new Uint8Array(bytes);
  crypto.getRandomValues(buf);
  return btoa(String.fromCharCode(...buf)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

interface MockToken {
  id: string;
  token: string;
  storeId: keyof typeof STORES;
  expiresAt: number;
  claimedAt: number | null;
}

const TOKEN_TTL_SEC = 5 * 60;
const SHORT_TTL_SEC = 20;

interface MockUser {
  id: string;
  nickname: string | null;
  cards: Map<string, number>;
  coupons: Coupon[];
}

const KAKAO_DEMO_ID = "kakao-demo";
let userSeq = 1;

function newUser(nickname: string | null, cards: [string, number][] = []): MockUser {
  return { id: `mock-user-${userSeq++}`, nickname, cards: new Map(cards), coupons: [] };
}

// State is created lazily on first use so that nothing in this module runs (or
// survives tree-shaking) in a production build where the mock is never called.
function createState() {
  return {
    devLoginEnabled: new URLSearchParams(location.search).get("mock_dev_login") !== "0",
    /** kakao_id of the logged-in user, or null. */
    current: null as string | null,
    users: new Map<string, MockUser>([
      [
        KAKAO_DEMO_ID,
        newUser("데모 손님", [
          ["demo", 3],
          ["bakery", 7],
        ]),
      ],
    ]),
    tokens: new Map<string, MockToken>(), // by id
    /** Consumed ad-hoc /c/<anything> tokens -> who consumed them and where. */
    consumed: new Map<string, { userId: string; storeId: keyof typeof STORES }>([
      ["reclaim", { userId: "mock-user-1", storeId: "demo" }],
    ]),
  };
}

let stateInstance: ReturnType<typeof createState> | null = null;
function st(): ReturnType<typeof createState> {
  stateInstance ??= createState();
  return stateInstance;
}

function storeRef(id: keyof typeof STORES): StoreRef {
  const s = STORES[id]!;
  return { public_id: s.public_id, name: s.name };
}

function findIssued(token: string): MockToken | undefined {
  for (const t of st().tokens.values()) if (t.token === token) return t;
  return undefined;
}

function tokenReason(token: string): Exclude<QrPreview["reason"], null> | null {
  if (token === "invalid") return "TOKEN_INVALID";
  if (token === "expired") return "TOKEN_EXPIRED";
  if (token === "used" || st().consumed.has(token)) return "TOKEN_USED";
  const issued = findIssued(token);
  if (issued) {
    if (issued.claimedAt !== null) return "TOKEN_USED";
    if (Date.now() >= issued.expiresAt) return "TOKEN_EXPIRED";
  }
  return null;
}

function currentUser(): MockUser {
  const { current, users } = st();
  const u = current === null ? undefined : users.get(current);
  if (!u) fail("UNAUTHORIZED", "로그인이 필요합니다");
  return u;
}

function requireLogin(): Me {
  const u = currentUser();
  return { id: u.id, nickname: u.nickname };
}

function loginAs(kakaoId: string, nickname: string | null): Me {
  let u = st().users.get(kakaoId);
  if (!u) {
    u = newUser(nickname);
    st().users.set(kakaoId, u);
  } else if (nickname !== null) {
    u.nickname = nickname;
  }
  st().current = kakaoId;
  return { id: u.id, nickname: u.nickname };
}

function requireStoreKey(key: string): void {
  if (!key || key === "invalid") fail("STORE_KEY_INVALID", "invalid store key");
}

function doClaim(token: string): ClaimResult {
  const user = currentUser();
  if (token === "badinput") fail("VALIDATION_ERROR");
  if (token === "csrf") fail("CSRF_REJECTED");

  // Idempotency: the same user re-claiming a token they consumed gets the
  // current card state, no new stamp, coupon_issued:false.
  const prior = st().consumed.get(token);
  if (prior && prior.userId === user.id) {
    const mine = prior.storeId;
    const s = STORES[mine]!;
    return { store: storeRef(mine), count: user.cards.get(mine) ?? 0, goal: s.goal, coupon_issued: false };
  }

  const reason = tokenReason(token);
  if (reason) fail(reason);
  // Rejected cooldown / rate limit does not consume the token.
  if (token === "cooldown") fail("COOLDOWN", "cooldown", 600);
  if (token === "ratelimit") fail("RATE_LIMITED", "rate limited", 30);

  const issued = findIssued(token);
  const storeId: keyof typeof STORES = issued?.storeId ?? "demo";
  const store = STORES[storeId]!;
  if (issued) issued.claimedAt = Date.now();
  st().consumed.set(token, { userId: user.id, storeId });

  let count = (user.cards.get(storeId) ?? 0) + 1;
  if (token === "goal") count = store.goal;
  let coupon_issued = false;
  if (count >= store.goal) {
    // Contract: count is the post-reset value when a coupon is issued.
    coupon_issued = true;
    count -= store.goal;
    user.coupons.unshift({
      id: randomToken(8),
      store: storeRef(storeId),
      status: "active",
      issued_at: new Date().toISOString(),
    });
  }
  user.cards.set(storeId, count);
  return { store: storeRef(storeId), count, goal: store.goal, coupon_issued };
}

export const mockApi: Api = {
  issueQrToken: (storeKey, signal) =>
    delay(() => {
      requireStoreKey(storeKey);
      const ttl = storeKey === "short" ? SHORT_TTL_SEC : TOKEN_TTL_SEC;
      const t: MockToken = {
        id: randomToken(9),
        token: randomToken(32),
        storeId: "demo",
        expiresAt: Date.now() + ttl * 1000,
        claimedAt: null,
      };
      st().tokens.set(t.id, t);
      return {
        id: t.id,
        url: `${location.origin}/c/${t.token}`,
        expires_at: new Date(t.expiresAt).toISOString(),
        ttl_seconds: ttl,
      };
    }, signal),

  getQrTokenState: (storeKey, id, signal) =>
    delay(() => {
      requireStoreKey(storeKey);
      const t = st().tokens.get(id);
      if (!t) fail("TOKEN_INVALID");
      const status = t.claimedAt !== null ? "claimed" : Date.now() >= t.expiresAt ? "expired" : "issued";
      return { id, status, claimed_at: t.claimedAt === null ? null : new Date(t.claimedAt).toISOString() };
    }, signal, 120),

  me: (signal) => delay(() => requireLogin(), signal, 150),

  logout: () =>
    delay(() => {
      st().current = null;
    }),

  previewQr: (token, signal) =>
    delay(() => {
      const reason = tokenReason(token);
      const issued = findIssued(token);
      // Contract: store is exposed only when the token is valid.
      const store = reason === null ? storeRef(issued?.storeId ?? "demo") : null;
      return { store, valid: reason === null, reason };
    }, signal),

  claim: (token) => delay(() => doClaim(token), undefined, 400),

  stampCards: (signal) =>
    delay(() => {
      return [...currentUser().cards.entries()].map(([id, count]) => {
        const s = STORES[id]!;
        return { store: storeRef(id), count, goal: s.goal, reward_text: s.reward_text };
      });
    }, signal),

  coupons: (signal) =>
    delay(() => {
      return [...currentUser().coupons];
    }, signal),

  withdraw: () =>
    delay(() => {
      const u = currentUser();
      // Contract: cards and coupons are deleted; logging in again creates a new user from zero.
      for (const [kakaoId, user] of st().users) if (user === u) st().users.delete(kakaoId);
      st().current = null;
    }, undefined, 400),

  devLoginStatus: (signal) => delay(() => st().devLoginEnabled, signal, 100),

  devLogin: (kakaoId, nickname) =>
    delay(() => {
      if (!st().devLoginEnabled) fail("UNKNOWN", "Not Found");
      if (!kakaoId || kakaoId.length > 64 || (nickname !== null && nickname.length > 100)) fail("VALIDATION_ERROR");
      return loginAs(kakaoId, nickname);
    }),

  promotions: (signal) =>
    delay(
      () =>
        Object.keys(STORES)
          .filter((id) => STORES[id]!.promo_text)
          .map((id) => ({ store: storeRef(id), promo_text: STORES[id]!.promo_text! })),
      signal,
    ),
};

/** Mock-only: stands in for the Kakao OAuth round trip. */
export function mockLogin(): void {
  loginAs(KAKAO_DEMO_ID, null);
}

/** Mock-only: pretend a customer scanned and claimed the given issued token. */
export function mockSimulateScan(id: string): void {
  const t = st().tokens.get(id);
  if (!t || t.claimedAt !== null || Date.now() >= t.expiresAt) return;
  t.claimedAt = Date.now();
}
