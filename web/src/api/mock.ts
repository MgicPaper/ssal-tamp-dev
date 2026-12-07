// In-app fake implementation of the API contract (ARCHITECTURE.md 3-1),
// enabled with VITE_MOCK=1. State lives in memory only and resets on reload.
//
// Special claim tokens (use them as /c/<token>):
//   invalid   -> TOKEN_INVALID (preview valid:false, claim 404)
//   expired   -> TOKEN_EXPIRED (preview valid:false, claim 410)
//   used      -> TOKEN_USED    (preview valid:false, claim 409)
//   cooldown  -> preview valid, claim 429 COOLDOWN
//   ratelimit -> preview valid, claim 429 RATE_LIMITED
//   badinput  -> preview valid, claim 422 VALIDATION_ERROR
//   goal      -> preview valid, claim completes the card and issues a coupon
//   anything else -> valid, one-time token for "데모 카페"
// Store keys: any non-empty key works except "invalid" (-> STORE_KEY_INVALID).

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
  NETWORK: 0,
  UNKNOWN: 500,
};

function fail(code: ErrorCode, message: string = code): never {
  throw new ApiError(ERROR_STATUS[code], code, message);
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

const TOKEN_TTL_MS = 5 * 60 * 1000;

const state = {
  me: null as Me | null,
  tokens: new Map<string, MockToken>(), // by id
  usedAdHoc: new Set<string>(), // ad-hoc /c/<anything> tokens already consumed
  cards: new Map<string, number>([
    ["demo", 3],
    ["bakery", 7],
  ]),
  coupons: [] as Coupon[],
};

function storeRef(id: keyof typeof STORES): StoreRef {
  const s = STORES[id]!;
  return { public_id: s.public_id, name: s.name };
}

function findIssued(token: string): MockToken | undefined {
  for (const t of state.tokens.values()) if (t.token === token) return t;
  return undefined;
}

function tokenReason(token: string): Exclude<QrPreview["reason"], null> | null {
  if (token === "invalid") return "TOKEN_INVALID";
  if (token === "expired") return "TOKEN_EXPIRED";
  if (token === "used") return "TOKEN_USED";
  const issued = findIssued(token);
  if (issued) {
    if (issued.claimedAt !== null) return "TOKEN_USED";
    if (Date.now() >= issued.expiresAt) return "TOKEN_EXPIRED";
    return null;
  }
  if (state.usedAdHoc.has(token)) return "TOKEN_USED";
  return null;
}

function requireLogin(): Me {
  if (!state.me) fail("UNAUTHORIZED", "로그인이 필요합니다");
  return state.me;
}

function requireStoreKey(key: string): void {
  if (!key || key === "invalid") fail("STORE_KEY_INVALID", "invalid store key");
}

function doClaim(token: string): ClaimResult {
  requireLogin();
  if (token === "badinput") fail("VALIDATION_ERROR");
  const reason = tokenReason(token);
  if (reason) fail(reason);
  if (token === "cooldown") fail("COOLDOWN");
  if (token === "ratelimit") fail("RATE_LIMITED");

  const issued = findIssued(token);
  const storeId: keyof typeof STORES = issued?.storeId ?? "demo";
  const store = STORES[storeId]!;
  if (issued) issued.claimedAt = Date.now();
  else state.usedAdHoc.add(token);

  let count = (state.cards.get(storeId) ?? 0) + 1;
  if (token === "goal") count = store.goal;
  let coupon_issued = false;
  if (count >= store.goal) {
    coupon_issued = true;
    count = store.goal;
    state.coupons.unshift({
      id: randomToken(8),
      store: storeRef(storeId),
      status: "active",
      issued_at: new Date().toISOString(),
    });
    state.cards.set(storeId, 0);
  } else {
    state.cards.set(storeId, count);
  }
  return { store: storeRef(storeId), count, goal: store.goal, coupon_issued };
}

export const mockApi: Api = {
  issueQrToken: (storeKey, signal) =>
    delay(() => {
      requireStoreKey(storeKey);
      const t: MockToken = {
        id: randomToken(9),
        token: randomToken(32),
        storeId: "demo",
        expiresAt: Date.now() + TOKEN_TTL_MS,
        claimedAt: null,
      };
      state.tokens.set(t.id, t);
      return { id: t.id, url: `${location.origin}/c/${t.token}`, expires_at: new Date(t.expiresAt).toISOString() };
    }, signal),

  getQrTokenState: (storeKey, id, signal) =>
    delay(() => {
      requireStoreKey(storeKey);
      const t = state.tokens.get(id);
      if (!t) fail("TOKEN_INVALID");
      const status = t.claimedAt !== null ? "claimed" : Date.now() >= t.expiresAt ? "expired" : "issued";
      return { id, status, claimed_at: t.claimedAt === null ? null : new Date(t.claimedAt).toISOString() };
    }, signal, 120),

  me: (signal) => delay(() => requireLogin(), signal, 150),

  logout: () =>
    delay(() => {
      state.me = null;
    }),

  previewQr: (token, signal) =>
    delay(() => {
      const reason = tokenReason(token);
      const issued = findIssued(token);
      const store = reason === "TOKEN_INVALID" ? null : storeRef(issued?.storeId ?? "demo");
      return { store, valid: reason === null, reason };
    }, signal),

  claim: (token) => delay(() => doClaim(token), undefined, 400),

  stampCards: (signal) =>
    delay(() => {
      requireLogin();
      return [...state.cards.entries()].map(([id, count]) => {
        const s = STORES[id]!;
        return { store: storeRef(id), count, goal: s.goal, reward_text: s.reward_text };
      });
    }, signal),

  coupons: (signal) =>
    delay(() => {
      requireLogin();
      return [...state.coupons];
    }, signal),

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
  state.me = { id: "mock-user-1", nickname: "데모 손님" };
}

/** Mock-only: pretend a customer scanned and claimed the given issued token. */
export function mockSimulateScan(id: string): void {
  const t = state.tokens.get(id);
  if (!t || t.claimedAt !== null || Date.now() >= t.expiresAt) return;
  t.claimedAt = Date.now();
  state.usedAdHoc.add(t.token);
}
