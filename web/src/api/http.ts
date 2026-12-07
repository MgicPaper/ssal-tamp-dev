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
]);

function fallbackCode(status: number): ErrorCode {
  if (status === 401) return "UNAUTHORIZED";
  if (status === 422) return "VALIDATION_ERROR";
  if (status === 429) return "RATE_LIMITED";
  return "UNKNOWN";
}

interface RequestOptions {
  method?: "GET" | "POST";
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
    throw new ApiError(res.status, code, message);
  }
  return data as T;
}

const seg = encodeURIComponent;

export const httpApi: Api = {
  issueQrToken: (storeKey, signal) =>
    request("/api/store/qr-tokens", {
      method: "POST",
      headers: { "X-Store-Key": storeKey },
      body: { type: "accumulate", count: 1 },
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
};
