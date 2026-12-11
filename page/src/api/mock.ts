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
//
// Owner admin: "데모 손님" (Kakao button) owns "데모 카페" and "밀가루 베이커리".
// Every dev-login user owns nothing (empty list). mockRevokeMembership() drops
// one membership so the next /api/admin call for that store is 404 NOT_FOUND.
// A key created in /admin works on /store for that store; a revoked one fails.
// Admin manual issuance with the reason "short" gets a 20 s TTL.

import {
  ApiError,
  KEY_LABEL_MAX,
  REASON_MAX,
  type Api,
  type ClaimResult,
  type Coupon,
  type DeviceKey,
  type ErrorCode,
  type IssuanceRecord,
  type Me,
  type QrPreview,
  type QrState,
  type QrTokenIssued,
  type QrTokenStatus,
  type StoreRef,
  type StoreSettings,
} from "./types";

const STORES: Record<string, StoreRef & { goal: number; reward_text: string; promo_text: string | null }> = {
  demo: { public_id: "01JDEMOCAFE0000000000000000", name: "데모 카페", goal: 10, reward_text: "아메리카노 1잔 무료", promo_text: "스탬프 2배 적립 이벤트 진행 중" },
  bakery: { public_id: "01JDEMOBAKERY00000000000000", name: "밀가루 베이커리", goal: 8, reward_text: "식빵 1개 무료", promo_text: "첫 방문 스탬프 +1" },
  tea: { public_id: "01JDEMOTEA000000000000000000", name: "찻잎 다방", goal: 12, reward_text: "음료 1잔 무료", promo_text: null },
};

/** Cooldowns changed in /admin (the mock claim flow does not enforce them). */
const COOLDOWNS = new Map<string, number>();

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
  NOT_FOUND: 404,
  MANUAL_DISABLED: 403,
  USER_NOT_FOUND: 404,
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
  createdAt: number;
  expiresAt: number;
  claimedAt: number | null;
  /** Anonymous code of whoever claimed it. */
  claimedBy: string | null;
  state: QrState;
  reason: string | null;
  issuedBy: IssuanceRecord["issued_by"];
}

interface MockKey extends DeviceKey {
  storeId: keyof typeof STORES;
  /** Plaintext, only so /store can recognise it (a real server keeps a hash). */
  secret: string | null;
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

const MIN = 60_000;
const DAY = 24 * 60 * MIN;

/** Past issuance records, newest first, mixing both states and all statuses. */
function seedTokens(storeId: keyof typeof STORES, count: number, spacingMs: number): MockToken[] {
  const reasons = ["결제 단말 오류로 직접 발급", "손님이 QR을 놓쳐 재발급", "전화 주문 결제분"];
  return Array.from({ length: count }, (_, i) => {
    const manual = i % 4 === 1;
    const createdAt = Date.now() - 10 * MIN - i * spacingMs;
    return {
      id: `${storeId}-seed-${i}`,
      token: randomToken(32),
      storeId,
      createdAt,
      expiresAt: createdAt + TOKEN_TTL_SEC * 1000,
      claimedAt: i % 5 === 3 ? null : createdAt + MIN,
      // One customer takes every manual stamp, so the repeat warning shows up.
      claimedBy: i % 5 === 3 ? null : manual ? "7KQ2MD" : ["M4XW9A", "R8TCE3", "B2NHV6"][i % 3]!,
      state: manual ? "manual" : "auto",
      reason: manual ? reasons[i % reasons.length]! : null,
      issuedBy: manual && i % 8 === 1 ? { kind: "user", label: "데모 손님" } : { kind: "key", label: "카운터 태블릿" },
    };
  });
}

function seedKey(storeId: keyof typeof STORES, id: string, label: string, ageDays: number, used: boolean, revoked: boolean): MockKey {
  const at = (days: number) => new Date(Date.now() - days * DAY).toISOString();
  return {
    storeId,
    secret: null,
    id,
    label,
    created_at: at(ageDays),
    last_used_at: used ? at(0.01) : null,
    revoked_at: revoked ? at(2) : null,
  };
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
    // by id
    tokens: new Map<string, MockToken>(
      [...seedTokens("demo", 64, DAY / 3), ...seedTokens("bakery", 6, DAY * 2)].map((t) => [t.id, t]),
    ),
    /** user id -> stores they own. */
    owners: new Map<string, Set<string>>([["mock-user-1", new Set(["demo", "bakery"])]]),
    keys: [
      seedKey("demo", "key-1", "카운터 태블릿", 30, true, false),
      seedKey("demo", "key-2", "예전 계산대", 90, true, true),
      seedKey("bakery", "key-3", "베이커리 키오스크", 5, false, false),
    ],
    /** Stores whose owner switched manual issuance off. */
    manualOff: new Set<string>(),
    /** One entry per coupon issued, for stats. */
    couponLog: [1, 3, 6, 9, 15, 22].map((d) => ({ storeId: "demo", at: Date.now() - d * DAY })),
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

/** The registered device key for this secret, or null for an ad-hoc demo key. */
function requireStoreKey(key: string): MockKey | null {
  const found = st().keys.find((k) => k.secret === key) ?? null;
  if (!key || key === "invalid" || found?.revoked_at) fail("STORE_KEY_INVALID", "invalid store key");
  return found;
}

function checkReason(reason: string): string {
  const trimmed = reason.trim();
  const n = [...trimmed].length;
  if (n < 1 || n > REASON_MAX) fail("VALIDATION_ERROR", "reason must be 1..200 chars");
  return trimmed;
}

function issueToken(
  storeId: keyof typeof STORES,
  state: QrState,
  reason: string | null,
  issuedBy: IssuanceRecord["issued_by"],
  ttl: number,
): QrTokenIssued {
  if (state === "manual" && st().manualOff.has(storeId)) fail("MANUAL_DISABLED", "manual issuance is off");
  const now = Date.now();
  const t: MockToken = {
    id: randomToken(9),
    token: randomToken(32),
    storeId,
    createdAt: now,
    expiresAt: now + ttl * 1000,
    claimedAt: null,
    claimedBy: null,
    state,
    reason,
    issuedBy,
  };
  st().tokens.set(t.id, t);
  return {
    id: t.id,
    url: `${location.origin}/c/${t.token}`,
    expires_at: new Date(t.expiresAt).toISOString(),
    ttl_seconds: ttl,
    state,
  };
}

function tokenStatus(t: MockToken): { status: QrTokenStatus; claimed_at: string | null } {
  const status = t.claimedAt !== null ? "claimed" : Date.now() >= t.expiresAt ? "expired" : "issued";
  return { status, claimed_at: t.claimedAt === null ? null : new Date(t.claimedAt).toISOString() };
}

/** A fixed-looking code per mock user (the server derives it with an HMAC per store). */
function mockCode(userId: string): string {
  return `MCK${userId.replace(/\D/g, "").padStart(3, "A")}`;
}

/** Contract: manual stamps by the same customer in the 7 days up to this claim; warns from 3. */
function claimerOf(t: MockToken): IssuanceRecord["claimed_by"] {
  const { claimedAt, claimedBy } = t;
  if (claimedAt === null || claimedBy === null) return null;
  const n = [...st().tokens.values()].filter(
    (o) =>
      o.storeId === t.storeId &&
      o.state === "manual" &&
      o.claimedBy === claimedBy &&
      o.claimedAt !== null &&
      o.claimedAt <= claimedAt &&
      o.claimedAt > claimedAt - 7 * DAY,
  ).length;
  return { code: claimedBy, manual_claims_7d: n, repeat_warning: t.state === "manual" && n >= 3 };
}

function settingsOf(storeId: keyof typeof STORES): StoreSettings {
  const { name, goal } = STORES[storeId]!;
  return {
    name,
    stamp_goal: goal,
    cooldown_sec: COOLDOWNS.get(String(storeId)) ?? 600,
    manual_issue_enabled: !st().manualOff.has(String(storeId)),
  };
}

/** Session + owner membership; anything else about the store is hidden behind 404. */
function requireOwner(publicId: string): keyof typeof STORES {
  const user = currentUser();
  for (const id of st().owners.get(user.id) ?? []) {
    if (STORES[id]!.public_id === publicId) return id;
  }
  fail("NOT_FOUND", "not found");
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
  if (issued) {
    issued.claimedAt = Date.now();
    issued.claimedBy = mockCode(user.id);
  }
  st().consumed.set(token, { userId: user.id, storeId });

  let count = (user.cards.get(storeId) ?? 0) + 1;
  if (token === "goal") count = store.goal;
  let coupon_issued = false;
  if (count >= store.goal) {
    // Contract: count is the post-reset value when a coupon is issued.
    coupon_issued = true;
    count -= store.goal;
    st().couponLog.push({ storeId, at: Date.now() });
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
  issueQrToken: (storeKey, state, reason, signal) =>
    delay(() => {
      const key = requireStoreKey(storeKey);
      if (state !== "auto" && state !== "manual") fail("VALIDATION_ERROR", "state");
      if (state === "auto" && reason !== null) fail("VALIDATION_ERROR", "reason not allowed for auto");
      const checked = state === "manual" ? checkReason(reason ?? "") : null;
      if (key) key.last_used_at = new Date().toISOString();
      return issueToken(
        key?.storeId ?? "demo",
        state,
        checked,
        { kind: "key", label: key?.label ?? "데모 기기" },
        storeKey === "short" ? SHORT_TTL_SEC : TOKEN_TTL_SEC,
      );
    }, signal),

  getQrTokenState: (storeKey, id, signal) =>
    delay(() => {
      requireStoreKey(storeKey);
      const t = st().tokens.get(id);
      if (!t) fail("TOKEN_INVALID");
      return { id, ...tokenStatus(t) };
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

  adminStores: (signal) =>
    delay(
      () => [...(st().owners.get(currentUser().id) ?? [])].map((id) => ({ store: storeRef(id), role: "owner" as const })),
      signal,
    ),

  adminKeys: (publicId, signal) =>
    delay(() => {
      const storeId = requireOwner(publicId);
      return st()
        .keys.filter((k) => k.storeId === storeId)
        .map(({ id, label, created_at, revoked_at, last_used_at }) => ({ id, label, created_at, revoked_at, last_used_at }));
    }, signal),

  adminCreateKey: (publicId, label) =>
    delay(() => {
      const storeId = requireOwner(publicId);
      const name = label.trim();
      if (!name || [...name].length > KEY_LABEL_MAX) fail("VALIDATION_ERROR", "label must be 1..50 chars");
      const secret = `sk_mock_${randomToken(24)}`;
      const key: MockKey = {
        storeId,
        secret,
        id: randomToken(9),
        label: name,
        created_at: new Date().toISOString(),
        revoked_at: null,
        last_used_at: null,
      };
      st().keys.push(key);
      return { id: key.id, label: key.label, key: secret };
    }),

  adminRevokeKey: (publicId, keyId) =>
    delay(() => {
      const storeId = requireOwner(publicId);
      const key = st().keys.find((k) => k.id === keyId && k.storeId === storeId);
      if (!key) fail("NOT_FOUND", "not found");
      key.revoked_at ??= new Date().toISOString(); // idempotent
    }),

  adminSettings: (publicId, signal) =>
    delay(() => settingsOf(requireOwner(publicId)), signal),

  adminUpdateSettings: (publicId, change) =>
    delay(() => {
      const storeId = requireOwner(publicId);
      if (change.name !== undefined) STORES[storeId]!.name = change.name.trim();
      if (change.stamp_goal !== undefined) STORES[storeId]!.goal = change.stamp_goal;
      if (change.cooldown_sec !== undefined) COOLDOWNS.set(storeId, change.cooldown_sec);
      if (change.manual_issue_enabled === true) st().manualOff.delete(storeId);
      if (change.manual_issue_enabled === false) st().manualOff.add(storeId);
      return settingsOf(storeId);
    }),

  adminTransferStore: (publicId, newOwnerId) =>
    delay(() => {
      const storeId = requireOwner(publicId);
      const from = currentUser().id;
      if (newOwnerId === from) fail("VALIDATION_ERROR", "new_owner_id");
      if (![...st().users.values()].some((u) => u.id === newOwnerId)) fail("USER_NOT_FOUND", "no such user");
      st().owners.get(from)!.delete(storeId);
      const theirs = st().owners.get(newOwnerId) ?? new Set<string>();
      st().owners.set(newOwnerId, theirs.add(storeId));
    }),

  adminIssueQr: (publicId, reason) =>
    delay(() => {
      const storeId = requireOwner(publicId);
      const label = currentUser().nickname ?? "점주";
      const checked = checkReason(reason);
      const ttl = checked === "short" ? SHORT_TTL_SEC : TOKEN_TTL_SEC;
      return issueToken(storeId, "manual", checked, { kind: "user", label }, ttl);
    }),

  adminQrState: (publicId, id, signal) =>
    delay(() => {
      const storeId = requireOwner(publicId);
      const t = st().tokens.get(id);
      if (!t || t.storeId !== storeId) fail("NOT_FOUND", "not found");
      return { id, ...tokenStatus(t) };
    }, signal, 120),

  adminQrLog: (publicId, query, signal) =>
    delay(() => {
      const storeId = requireOwner(publicId);
      const all = [...st().tokens.values()].filter((t) => t.storeId === storeId).sort((a, b) => b.createdAt - a.createdAt);
      let from = 0;
      if (query.before !== undefined) {
        const i = all.findIndex((t) => t.id === query.before);
        if (i < 0) fail("VALIDATION_ERROR", "before");
        from = i + 1;
      }
      return all.slice(from, from + (query.limit ?? 50)).map((t) => ({
        id: t.id,
        state: t.state,
        reason: t.reason,
        issued_by: t.issuedBy,
        created_at: new Date(t.createdAt).toISOString(),
        ...tokenStatus(t),
        claimed_by: claimerOf(t),
      }));
    }, signal, 150),

  adminStats: (publicId, days, signal) =>
    delay(() => {
      const storeId = requireOwner(publicId);
      const since = Date.now() - days * DAY;
      const issued = { auto: 0, manual: 0 };
      const claimed = { auto: 0, manual: 0 };
      for (const t of st().tokens.values()) {
        if (t.storeId !== storeId || t.createdAt < since) continue;
        issued[t.state] += 1;
        if (t.claimedAt !== null) claimed[t.state] += 1;
      }
      const coupons_issued = st().couponLog.filter((c) => c.storeId === storeId && c.at >= since).length;
      return { days, issued, claimed, coupons_issued };
    }, signal),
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
  t.claimedBy = "R8TCE3";
}

/** Mock-only: the operator removed the logged-in user from this store. */
export function mockRevokeMembership(publicId: string): void {
  const owned = st().owners.get(currentUser().id);
  for (const id of owned ?? []) if (STORES[id]!.public_id === publicId) owned!.delete(id);
}
