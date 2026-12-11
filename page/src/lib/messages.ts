import { ApiError, type ErrorCode } from "../api";

export const ERROR_MESSAGES: Record<ErrorCode, string> = {
  UNAUTHORIZED: "로그인이 필요해요. 카카오로 로그인한 뒤 다시 시도해주세요.",
  STORE_KEY_INVALID: "업체 키가 올바르지 않아요. 키를 다시 확인해주세요.",
  TOKEN_INVALID: "유효하지 않은 QR이에요. QR을 다시 스캔하거나 점원에게 문의해주세요.",
  TOKEN_EXPIRED: "만료된 QR이에요. 점원에게 새 QR을 요청해주세요.",
  TOKEN_USED: "이미 적립된 QR이에요. 새로 결제하셨다면 점원에게 새 QR을 요청해주세요.",
  COOLDOWN: "이 매장에서 방금 적립하셨어요. 잠시 후 다시 시도해주세요.",
  RATE_LIMITED: "요청이 너무 많아요. 잠시 후 다시 시도해주세요.",
  VALIDATION_ERROR: "요청 형식이 올바르지 않아요. QR을 다시 스캔해주세요.",
  CSRF_REJECTED: "보안 확인에 실패했어요. 페이지를 새로고침한 뒤 다시 시도해주세요.",
  OAUTH_STATE_INVALID: "로그인이 취소되었거나 만료되었어요. 다시 시도해주세요.",
  KAKAO_LOGIN_FAILED: "카카오 로그인에 실패했어요. 잠시 후 다시 시도해주세요.",
  KAKAO_NOT_CONFIGURED: "지금은 카카오 로그인을 사용할 수 없어요. 잠시 후 다시 시도해주세요.",
  NOT_FOUND: "찾을 수 없거나 접근 권한이 없어요.",
  MANUAL_DISABLED: "점주가 수동 발급을 꺼 두었어요. 필요하면 점주에게 문의해주세요.",
  USER_NOT_FOUND: "이 ID의 회원을 찾을 수 없어요. ID를 다시 확인하고, 새 점주가 먼저 로그인했는지 확인해주세요.",
  NETWORK: "인터넷 연결을 확인한 뒤 다시 시도해주세요.",
  UNKNOWN: "일시적인 오류가 발생했어요. 잠시 후 다시 시도해주세요.",
};

/** First sentence for codes whose second sentence depends on `Retry-After`. */
const WAIT_PREFIX: Partial<Record<ErrorCode, string>> = {
  COOLDOWN: "이 매장에서 방금 적립하셨어요.",
  RATE_LIMITED: "요청이 너무 많아요.",
};

/** "N분 후 다시 시도해주세요" (minutes rounded up), or seconds when under a minute. */
export function retryHint(sec: number): string {
  if (sec < 60) return `${Math.max(1, Math.ceil(sec))}초 후 다시 시도해주세요.`;
  return `${Math.ceil(sec / 60)}분 후 다시 시도해주세요.`;
}

export function errorCode(err: unknown): ErrorCode {
  return err instanceof ApiError ? err.code : "UNKNOWN";
}

export function errorMessage(err: unknown): string {
  const code = errorCode(err);
  const prefix = WAIT_PREFIX[code];
  if (prefix && err instanceof ApiError && err.retryAfterSec !== null) {
    return `${prefix} ${retryHint(err.retryAfterSec)}`;
  }
  return ERROR_MESSAGES[code];
}

/** Errors where pressing "다시 시도" can plausibly succeed. */
export function isRetryable(code: ErrorCode): boolean {
  return code === "NETWORK" || code === "UNKNOWN" || code === "RATE_LIMITED" || code === "CSRF_REJECTED";
}

export function isAbort(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

const dateFmt = new Intl.DateTimeFormat("ko-KR", { dateStyle: "medium", timeStyle: "short" });

export function formatDate(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : dateFmt.format(d);
}
