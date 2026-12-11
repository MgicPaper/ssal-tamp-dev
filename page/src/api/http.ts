import { ApiError, type Api, type ErrorCode } from "./types";

const KNOWN_CODES: ReadonlySet<string> = new Set<ErrorCode>([
  "UNAUTHORIZED",
  "STORE_KEY_INVALID",
  "TOKEN_INVALID",
  "TOKEN_EXPIRED",
  "TOKEN_USED",
  "COOLDOWN",
  "RATE_LIMITED",
  "VALIDATION_ERROR",
  "CSRF_REJECTED",
  "OAUTH_STATE_INVALID",
  "KAKAO_LOGIN_FAILED",
  "KAKAO_NOT_CONFIGURED",
  "NOT_FOUND",
  "MANUAL_DISABLED",
  "USER_NOT_FOUND",
]);

/** `Retry-After` is either delta-seconds or an HTTP-date. */
function parseRetryAfter(value: string | null): number | null {
  if (!value) return null;
  const trimmed = value.trim();
  if (/^\d+$/.test(trimmed)) return Number(trimmed);
  const date = Date.parse(trimmed);
  if (Number.isNaN(date)) return null;
  return Math.max(0, Math.ceil((date - Date.now()) / 1000));
}

function fallbackCode(status: number): ErrorCode {
  if (status === 401) return "UNAUTHORIZED";
  if (status === 403) return "CSRF_REJECTED";
  if (status === 404) return "NOT_FOUND";
  if (status === 422) return "VALIDATION_ERROR";
  if (status === 429) return "RATE_LIMITED";
  return "UNKNOWN";
}

interface RequestOptions {
  method?: "GET" | "POST" | "PATCH";
  body?: unknown;
  headers?: Record<string, string>;
  signal?: AbortSignal;
}

async function request<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json", ...opts.headers };
  let body: string | undefined;
  if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.body);
  }

  let res: Response;
  try {
    res = await fetch(path, {
      method: opts.method ?? "GET",
      headers,
      body,
      credentials: "same-origin",
      cache: "no-store",
      redirect: "error",
      signal: opts.signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    throw new ApiError(0, "NETWORK", "network error");
  }

  if (res.status === 204) return undefined as T;

  let data: unknown = null;
  const text = await res.text();
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }

  if (!res.ok) {
    const err = (data as { error?: { code?: unknown; message?: unknown } } | null)?.error;
    const code =
      typeof err?.code === "string" && KNOWN_CODES.has(err.code)
        ? (err.code as ErrorCode)
        : fallbackCode(res.status);
    const message = typeof err?.message === "string" ? err.message : res.statusText;
    throw new ApiError(res.status, code, message, parseRetryAfter(res.headers.get("Retry-After")));
  }
  return data as T;
}

const seg = encodeURIComponent;

export const httpApi: Api = {
  issueQrToken: (storeKey, state, reason, signal) =>
    request(`/api/store/qr-tokens?state=${state}`, {
      method: "POST",
      headers: { "X-Store-Key": storeKey },
      body: state === "manual" ? { type: "accumulate", count: 1, reason } : { type: "accumulate", count: 1 },
      signal,
    }),
  getQrTokenState: (storeKey, id, signal) =>
    request(`/api/store/qr-tokens/${seg(id)}`, { headers: { "X-Store-Key": storeKey }, signal }),
  me: (signal) => request("/api/auth/me", { signal }),
  logout: () => request("/api/auth/logout", { method: "POST" }),
  previewQr: (token, signal) => request(`/api/public/qr/${seg(token)}`, { signal }),
  claim: (token) => request("/api/stamps/claim", { method: "POST", body: { token } }),
  stampCards: (signal) => request("/api/me/stamp-cards", { signal }),
  coupons: (signal) => request("/api/me/coupons", { signal }),
  promotions: (signal) => request("/api/public/promotions", { signal }),
  withdraw: () => request("/api/me/withdraw", { method: "POST", body: { confirm: true } }),
  devLoginStatus: async (signal) => {
    try {
      const res = await request<{ dev_login?: unknown } | null>("/api/auth/dev/status", { signal });
      return res?.dev_login === true;
    } catch (e) {
      if (e instanceof DOMException && e.name === "AbortError") throw e;
      return false; // 404 (not a dev server) or any failure: hide dev login silently.
    }
  },
  adminStores: (signal) => request("/api/admin/stores", { signal }),
  adminKeys: (publicId, signal) => request(`/api/admin/stores/${seg(publicId)}/keys`, { signal }),
  adminCreateKey: (publicId, label) =>
    request(`/api/admin/stores/${seg(publicId)}/keys`, { method: "POST", body: { label } }),
  adminRevokeKey: (publicId, keyId) =>
    request(`/api/admin/stores/${seg(publicId)}/keys/${seg(keyId)}/revoke`, { method: "POST" }),
  adminSettings: (publicId, signal) => request(`/api/admin/stores/${seg(publicId)}/settings`, { signal }),
  adminUpdateSettings: (publicId, change) =>
    request(`/api/admin/stores/${seg(publicId)}/settings`, { method: "PATCH", body: change }),
  adminTransferStore: (publicId, newOwnerId) =>
    request(`/api/admin/stores/${seg(publicId)}/transfer`, { method: "POST", body: { new_owner_id: newOwnerId } }),
  adminIssueQr: (publicId, reason) =>
    request(`/api/admin/stores/${seg(publicId)}/qr-tokens`, { method: "POST", body: { reason } }),
  adminQrState: (publicId, id, signal) =>
    request(`/api/admin/stores/${seg(publicId)}/qr-tokens/${seg(id)}`, { signal }),
  adminQrLog: (publicId, query, signal) => {
    const qs = new URLSearchParams();
    if (query.limit !== undefined) qs.set("limit", String(query.limit));
    if (query.before !== undefined) qs.set("before", query.before);
    const q = qs.toString();
    return request(`/api/admin/stores/${seg(publicId)}/qr-tokens${q ? `?${q}` : ""}`, { signal });
  },
  adminStats: (publicId, days, signal) =>
    request(`/api/admin/stores/${seg(publicId)}/stats?days=${encodeURIComponent(String(days))}`, { signal }),
  devLogin: (kakaoId, nickname) =>
    request("/api/auth/dev/login", { method: "POST", body: { kakao_id: kakaoId, nickname } }),
};
