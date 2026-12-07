import { httpApi } from "./http";
import { mockApi, mockLogin } from "./mock";
import type { Api } from "./types";

export * from "./types";

// `VITE_MOCK=1 npm run dev`, or `npm run dev:mock` (vite --mode mock).
export const IS_MOCK = import.meta.env.VITE_MOCK === "1" || import.meta.env.MODE === "mock";

export const api: Api = IS_MOCK ? mockApi : httpApi;

/** Only relative, same-origin paths are allowed as `next` (mirrors the server rule). */
export function safeNext(next: string): string {
  return next.startsWith("/") && !next.startsWith("//") && !next.startsWith("/\\") ? next : "/";
}

export function kakaoLoginUrl(next: string): string {
  return `/api/auth/kakao/login?next=${encodeURIComponent(safeNext(next))}`;
}

/**
 * Starts the Kakao login. Real mode: full-page navigation to the backend,
 * which 302s to Kakao and eventually back to `next` (returns "navigating").
 * Mock mode: logs in in-memory without a reload (returns "logged-in") so the
 * caller can simply re-fetch `/api/auth/me`.
 */
export function startKakaoLogin(next: string): "navigating" | "logged-in" {
  if (IS_MOCK) {
    mockLogin();
    return "logged-in";
  }
  window.location.assign(kakaoLoginUrl(next));
  return "navigating";
}

let devLoginPromise: Promise<boolean> | null = null;

/**
 * Whether the dev-only login is available. Asked once per page load
 * (`GET /api/auth/dev/status`); anything but 200 {"dev_login": true} hides it.
 */
export function devLoginAvailable(): Promise<boolean> {
  devLoginPromise ??= api.devLoginStatus().catch(() => false);
  return devLoginPromise;
}
