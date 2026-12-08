import { REASON_MAX } from "../api";
import { errorCode, errorMessage } from "./messages";

/** Length as the server counts it: code points, after trimming. */
export function reasonLength(value: string): number {
  return [...value.trim()].length;
}

/** Korean message when the reason is unusable, or null when it can be sent. */
export function reasonProblem(value: string): string | null {
  const n = reasonLength(value);
  if (n === 0) return "수동 발급 사유를 입력해주세요.";
  if (n > REASON_MAX) return `사유는 ${REASON_MAX}자 이내로 입력해주세요.`;
  return null;
}

/** Like errorMessage, but 422 talks about the form instead of re-scanning a QR. */
export function formErrorMessage(err: unknown): string {
  return errorCode(err) === "VALIDATION_ERROR" ? "입력한 내용을 확인한 뒤 다시 시도해주세요." : errorMessage(err);
}
