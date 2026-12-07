import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, IS_MOCK, type QrTokenIssued, type QrTokenStatus } from "../api";
import { mockSimulateScan } from "../api/mock";
import { LiveStatus } from "../components/LiveStatus";
import { QrCode } from "../components/QrCode";
import { errorCode, errorMessage, formatDate, isAbort } from "../lib/messages";

const POLL_MS = 2000;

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

function formatRemaining(ms: number): string {
  const s = Math.max(0, Math.ceil(ms / 1000));
  return `${Math.floor(s / 60)}분 ${String(s % 60).padStart(2, "0")}초`;
}

export function StorePage() {
  // Demo only: the key lives in React state (memory) and is never persisted.
  const [storeKey, setStoreKey] = useState("");
  const [issuing, setIssuing] = useState(false);
  const [qr, setQr] = useState<QrTokenIssued | null>(null);
  // Local deadline on the performance.now() clock: ttl_seconds counted from when
  // the response arrived, so a skewed device clock cannot distort the countdown.
  const [deadline, setDeadline] = useState<number | null>(null);
  const [status, setStatus] = useState<QrTokenStatus | null>(null);
  const [claimedAt, setClaimedAt] = useState<string | null>(null);
  const [error, setError] = useState("");
  const issueAbort = useRef<AbortController | null>(null);

  const now = useNow(status === "issued");
  const remaining = deadline === null ? null : deadline - now;

  // Poll the token state every ~2s until claimed/expired; stop on unmount or new QR.
  useEffect(() => {
    if (!qr || status !== "issued") return;
    const ac = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    const key = storeKey;

    const tick = async () => {
      try {
        const s = await api.getQrTokenState(key, qr.id, ac.signal);
        if (ac.signal.aborted) return;
        if (s.status !== "issued") {
          setStatus(s.status);
          setClaimedAt(s.claimed_at);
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
        if (code === "STORE_KEY_INVALID" || code === "TOKEN_INVALID") {
          setError(errorMessage(e));
          setStatus(null);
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
    // storeKey intentionally excluded: editing the field must not restart polling.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [qr, status]);

  useEffect(() => () => issueAbort.current?.abort(), []);

  async function issue(e: FormEvent) {
    e.preventDefault();
    const key = storeKey.trim();
    if (!key) {
      setError("업체 키를 입력해주세요.");
      return;
    }
    issueAbort.current?.abort();
    const ac = new AbortController();
    issueAbort.current = ac;
    setIssuing(true);
    setError("");
    try {
      const res = await api.issueQrToken(key, ac.signal);
      const receivedAt = performance.now();
      setDeadline(
        typeof res.ttl_seconds === "number" && Number.isFinite(res.ttl_seconds) ? receivedAt + res.ttl_seconds * 1000 : null,
      );
      setQr(res);
      setStatus("issued");
      setClaimedAt(null);
    } catch (err) {
      if (!isAbort(err)) setError(errorMessage(err));
    } finally {
      if (issueAbort.current === ac) setIssuing(false);
    }
  }

  let live: { tone: "info" | "success" | "error"; text: string } = { tone: "info", text: "" };
  if (error) live = { tone: "error", text: error };
  else if (status === "claimed") live = { tone: "success", text: "적립 완료! 손님에게 스탬프가 적립됐어요." };
  else if (status === "expired") live = { tone: "error", text: "QR이 만료됐어요. 새 QR을 발급해주세요." };
  else if (status === "issued") live = { tone: "info", text: "QR을 발급했어요. 손님이 스캔하면 여기에 표시돼요." };

  const showQr = qr && status === "issued";

  return (
    <div className="page store">
      <h1>매장용 적립 QR</h1>
      <p className="demo-note">
        <strong>데모 페이지</strong> — 업체 키는 이 탭의 메모리에만 보관되고 저장되지 않아요. 새로고침하면 다시 입력해야 해요.
        {IS_MOCK && " (모의 모드: 아무 키나 입력, 'invalid'는 실패)"}
      </p>

      <form className="stack" onSubmit={issue}>
        <label htmlFor="store-key">업체 키 (데모)</label>
        <input
          id="store-key"
          type="password"
          autoComplete="off"
          spellCheck={false}
          value={storeKey}
          onChange={(ev) => setStoreKey(ev.target.value)}
          placeholder="sk_live_..."
        />
        <button type="submit" className="btn btn-primary btn-xl" disabled={issuing}>
          {issuing ? "발급 중…" : status === "issued" ? "새 적립 QR 발급" : "적립 QR 발급"}
        </button>
      </form>

      <LiveStatus tone={live.tone}>{live.text}</LiveStatus>

      {status === "claimed" && (
        <section className="card claimed-banner" aria-label="적립 결과">
          <p className="claimed-big">
            <span aria-hidden="true">✅ </span>적립 완료
          </p>
          {claimedAt && <p className="hint">{formatDate(claimedAt)}</p>}
        </section>
      )}

      {status === "expired" && (
        <section className="card expired-banner" aria-label="QR 만료">
          <p className="claimed-big">
            <span aria-hidden="true">⌛ </span>QR 만료
          </p>
        </section>
      )}

      {showQr && (
        <section className="card qr-card" aria-label="적립 QR">
          <QrCode value={qr.url} label="손님 적립용 QR 코드. 손님 휴대폰 카메라로 스캔하세요." />
          <p className="countdown" aria-hidden={remaining === null}>
            {remaining === null ? "" : remaining > 0 ? `남은 시간 ${formatRemaining(remaining)}` : "만료 확인 중…"}
          </p>
          <p className="hint">손님이 휴대폰 카메라로 스캔하면 자동으로 적립돼요.</p>
          {IS_MOCK && (
            <div className="stack mock-tools">
              <button type="button" className="btn btn-secondary" onClick={() => mockSimulateScan(qr.id)}>
                (모의) 손님이 스캔한 것으로 처리
              </button>
              <p className="hint mono">{qr.url}</p>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
