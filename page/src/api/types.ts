// Types mirror ARCHITECTURE.md section 3-1 exactly. Do not change field names
// without updating the contract.

export interface StoreRef {
  public_id: string;
  name: string;
}

export type QrTokenStatus = "issued" | "claimed" | "expired";

/** How a QR was issued: `auto` = device reported automatic, `manual` = person with a reason. */
export type QrState = "auto" | "manual";

export interface QrTokenIssued {
  id: string;
  url: string;
  expires_at: string;
  /** Count down from this, starting when the response arrives (avoids client clock skew). */
  ttl_seconds: number;
  state: QrState;
}

export type StoreRole = "owner" | "staff";

export interface AdminStore {
  store: StoreRef;
  role: StoreRole;
}

export interface DeviceKey {
  id: string;
  label: string;
  created_at: string;
  revoked_at: string | null;
  last_used_at: string | null;
}

/** `key` is the plaintext device key, returned exactly once. Never persist it. */
export interface CreatedDeviceKey {
  id: string;
  label: string;
  key: string;
}

export interface IssuanceRecord {
  id: string;
  state: QrState;
  reason: string | null;
  issued_by: { kind: "key" | "user"; label: string };
  created_at: string;
  status: QrTokenStatus;
  claimed_at: string | null;
  claimed_by: Claimer | null;
}

/** The customer who claimed, as a per-store anonymous code (never a nickname or user id). */
export interface Claimer {
  code: string;
  /** Manual stamps this customer got here in the 7 days up to this claim, itself included. */
  manual_claims_7d: number;
  /** The server decides the threshold. */
  repeat_warning: boolean;
}

export interface StoreSettings {
  name: string;
  stamp_goal: number;
  /** Seconds before the same customer can stamp again; 0 = no wait. */
  cooldown_sec: number;
  /** false: the server refuses every manual issuance for this store (403 MANUAL_DISABLED). */
  manual_issue_enabled: boolean;
}

export interface StoreStats {
  days: number;
  issued: { auto: number; manual: number };
  claimed: { auto: number; manual: number };
  coupons_issued: number;
}

export interface QrLogQuery {
  limit?: number;
  /** id of the oldest record already shown (pagination, newest first). */
  before?: string;
}

/** Manual issuance reason: 1..200 chars after trimming (contract 3-1). */
export const REASON_MAX = 200;

/** Store settings limits (contract 3-1). */
export const STORE_NAME_MAX = 100;
export const STAMP_GOAL_MAX = 50;
export const COOLDOWN_MAX_SEC = 7 * 24 * 60 * 60;

/** Device key label: 1..50 chars after trimming (contract 3-1). */
export const KEY_LABEL_MAX = 50;

export interface QrTokenState {
  id: string;
  status: QrTokenStatus;
  claimed_at: string | null;
}

export interface Me {
  id: string;
  nickname: string | null;
}

export type TokenReason = "TOKEN_INVALID" | "TOKEN_EXPIRED" | "TOKEN_USED";

export interface QrPreview {
  store: StoreRef | null;
  valid: boolean;
  reason: TokenReason | null;
}

export interface ClaimResult {
  store: StoreRef;
  count: number;
  goal: number;
  coupon_issued: boolean;
}

export interface StampCard {
  store: StoreRef;
  count: number;
  goal: number;
  reward_text: string;
}

export type CouponStatus = "active" | "used" | "expired";

export interface Coupon {
  id: string;
  store: StoreRef;
  status: CouponStatus;
  issued_at: string;
}

export interface Promotion {
  store: StoreRef;
  promo_text: string;
}

/** Error codes from the contract, plus two client-side codes. */
export type ErrorCode =
  | "UNAUTHORIZED"
  | "STORE_KEY_INVALID"
  | "TOKEN_INVALID"
  | "TOKEN_EXPIRED"
  | "TOKEN_USED"
  | "COOLDOWN"
  | "RATE_LIMITED"
  | "VALIDATION_ERROR"
  | "CSRF_REJECTED"
  | "OAUTH_STATE_INVALID"
  | "KAKAO_LOGIN_FAILED"
  | "KAKAO_NOT_CONFIGURED"
  | "NOT_FOUND"
  | "MANUAL_DISABLED"
  | "USER_NOT_FOUND"
  // client-side only:
  | "NETWORK"
  | "UNKNOWN";

/** Codes the backend sends to the SPA as `/?login_error=<code>` after a failed Kakao login. */
export const LOGIN_ERROR_CODES = ["OAUTH_STATE_INVALID", "KAKAO_LOGIN_FAILED", "KAKAO_NOT_CONFIGURED"] as const;
export type LoginErrorCode = (typeof LOGIN_ERROR_CODES)[number];

export function isLoginErrorCode(value: string | null): value is LoginErrorCode {
  return value !== null && (LOGIN_ERROR_CODES as readonly string[]).includes(value);
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: ErrorCode;
  /** Parsed `Retry-After` header in seconds (sent with COOLDOWN / RATE_LIMITED). */
  readonly retryAfterSec: number | null;

  constructor(status: number, code: ErrorCode, message: string, retryAfterSec: number | null = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.retryAfterSec = retryAfterSec;
  }
}

/** The surface both the real HTTP client and the mock implement. */
export interface Api {
  /** `reason` is sent only for `manual` (contract: auto + reason is a VALIDATION_ERROR). */
  issueQrToken(storeKey: string, state: QrState, reason: string | null, signal?: AbortSignal): Promise<QrTokenIssued>;
  getQrTokenState(storeKey: string, id: string, signal?: AbortSignal): Promise<QrTokenState>;
  me(signal?: AbortSignal): Promise<Me>;
  logout(): Promise<void>;
  previewQr(token: string, signal?: AbortSignal): Promise<QrPreview>;
  claim(token: string): Promise<ClaimResult>;
  stampCards(signal?: AbortSignal): Promise<StampCard[]>;
  coupons(signal?: AbortSignal): Promise<Coupon[]>;
  promotions(signal?: AbortSignal): Promise<Promotion[]>;
  /** `POST /api/me/withdraw {"confirm": true}` -> 204. Irreversible. */
  withdraw(): Promise<void>;
  /** `GET /api/auth/dev/status`: true only for 200 {"dev_login": true}; 404 -> false. */
  devLoginStatus(signal?: AbortSignal): Promise<boolean>;
  /** `POST /api/auth/dev/login` (dev only): sets the session cookie like a Kakao login. */
  devLogin(kakaoId: string, nickname: string | null): Promise<Me>;

  // Owner admin (/api/admin/*): session + owner membership; non-member store -> 404 NOT_FOUND.
  adminStores(signal?: AbortSignal): Promise<AdminStore[]>;
  adminKeys(publicId: string, signal?: AbortSignal): Promise<DeviceKey[]>;
  adminCreateKey(publicId: string, label: string): Promise<CreatedDeviceKey>;
  adminRevokeKey(publicId: string, keyId: string): Promise<void>;
  adminSettings(publicId: string, signal?: AbortSignal): Promise<StoreSettings>;
  adminUpdateSettings(publicId: string, change: Partial<StoreSettings>): Promise<StoreSettings>;
  /** 204. Throws USER_NOT_FOUND for an unknown or withdrawn member. */
  adminTransferStore(publicId: string, newOwnerId: string): Promise<void>;
  adminIssueQr(publicId: string, reason: string): Promise<QrTokenIssued>;
  adminQrState(publicId: string, id: string, signal?: AbortSignal): Promise<QrTokenState>;
  adminQrLog(publicId: string, query: QrLogQuery, signal?: AbortSignal): Promise<IssuanceRecord[]>;
  adminStats(publicId: string, days: number, signal?: AbortSignal): Promise<StoreStats>;
}
