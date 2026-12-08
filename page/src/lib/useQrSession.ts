import { useCallback, useEffect, useRef, useState } from "react";
import type { QrTokenIssued, QrTokenState, QrTokenStatus } from "../api";
import { errorCode, errorMessage, isAbort } from "./messages";

const POLL_MS = 2000;

export type QrCheck = (signal: AbortSignal) => Promise<Pick<QrTokenState, "status" | "claimed_at">>;

/** Monotonic clock (ms) ticking while active; immune to wall-clock changes. */
function useNow(active: boolean): number {
  const [now, setNow] = useState(() => performance.now());
  useEffect(() => {
    if (!active) return;
    setNow(performance.now());
    const t = setInterval(() => setNow(performance.now()), 250);
    return () => clearInterval(t);
  }, [active]);
  return now;
}

/**
 * One issued QR on screen: countdown plus status polling until claimed/expired.
 * Polling stops on unmount or when a new QR is started.
 * `onFatal` gets errors after which polling cannot continue.
 * `onSettled` runs once per QR, when it turns claimed or expired.
 */
export function useQrSession(onFatal?: (e: unknown) => void, onSettled?: () => void) {
  const [current, setCurrent] = useState<{ qr: QrTokenIssued; check: QrCheck; deadline: number | null } | null>(null);
  const [status, setStatus] = useState<QrTokenStatus | null>(null);
  const [claimedAt, setClaimedAt] = useState<string | null>(null);
  const [pollError, setPollError] = useState("");
  const fatalRef = useRef(onFatal);
  const settledRef = useRef(onSettled);
  useEffect(() => {
    fatalRef.current = onFatal;
    settledRef.current = onSettled;
  });

  const now = useNow(status === "issued");
  const deadline = current?.deadline ?? null;

  /** Call as soon as the issue response arrives: ttl_seconds is counted from now. */
  const start = useCallback((qr: QrTokenIssued, check: QrCheck) => {
    const ttl = qr.ttl_seconds;
    setCurrent({
      qr,
      check,
      deadline: typeof ttl === "number" && Number.isFinite(ttl) ? performance.now() + ttl * 1000 : null,
    });
    setStatus("issued");
    setClaimedAt(null);
    setPollError("");
  }, []);

  useEffect(() => {
    if (!current || status !== "issued") return;
    const ac = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;

    const tick = async () => {
      try {
        const s = await current.check(ac.signal);
        if (ac.signal.aborted) return;
        if (s.status !== "issued") {
          setStatus(s.status);
          setClaimedAt(s.claimed_at);
          settledRef.current?.();
          if (s.status === "claimed") {
            try {
              navigator.vibrate?.(120);
            } catch {
              /* unsupported */
            }
          }
          return;
        }
      } catch (e) {
        if (isAbort(e) || ac.signal.aborted) return;
        const code = errorCode(e);
        if (code === "STORE_KEY_INVALID" || code === "TOKEN_INVALID" || code === "UNAUTHORIZED" || code === "NOT_FOUND") {
          setPollError(errorMessage(e));
          setStatus(null);
          fatalRef.current?.(e);
          return;
        }
        // Transient (network / rate limit): keep polling.
      }
      timer = setTimeout(tick, POLL_MS);
    };
    timer = setTimeout(tick, POLL_MS);
    return () => {
      ac.abort();
      if (timer) clearTimeout(timer);
    };
  }, [current, status]);

  return {
    qr: current?.qr ?? null,
    status,
    claimedAt,
    pollError,
    remaining: deadline === null ? null : deadline - now,
    start,
    clearError: useCallback(() => setPollError(""), []),
  };
}

export type QrSession = ReturnType<typeof useQrSession>;

/** Text for the always-mounted live region above the QR. */
export function qrLiveStatus(session: QrSession, error: string): { tone: "info" | "success" | "error"; text: string } {
  const message = error || session.pollError;
  if (message) return { tone: "error", text: message };
  if (session.status === "claimed") return { tone: "success", text: "적립 완료! 손님에게 스탬프가 적립됐어요." };
  if (session.status === "expired") return { tone: "error", text: "QR이 만료됐어요. 새 QR을 발급해주세요." };
  if (session.status === "issued") return { tone: "info", text: "QR을 발급했어요. 손님이 스캔하면 여기에 표시돼요." };
  return { tone: "info", text: "" };
}
