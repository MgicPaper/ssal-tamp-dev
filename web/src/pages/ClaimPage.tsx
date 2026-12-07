import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router";
import { api, ApiError, type ClaimResult, type ErrorCode, type StoreRef } from "../api";
import { KakaoLoginButton } from "../components/KakaoLoginButton";
import { LiveStatus } from "../components/LiveStatus";
import { StampGrid } from "../components/StampGrid";
import { ERROR_MESSAGES, errorCode, isAbort, isRetryable } from "../lib/messages";

// token_urlsafe(32) produces 43 chars of [A-Za-z0-9_-]; allow some slack.
const TOKEN_RE = /^[A-Za-z0-9_-]{1,128}$/;

// Module-level de-duplication: one claim request per token for the lifetime of
// the page. Survives React StrictMode's double effect run, remounts and double
// taps. Successful results are kept so navigating back re-shows the result
// instead of TOKEN_USED; failures are dropped so "다시 시도" can re-send.
const inflight = new Map<string, Promise<ClaimResult>>();
const results = new Map<string, ClaimResult>();
const vibrated = new Set<string>();

function claimOnce(token: string): Promise<ClaimResult> {
  let p = inflight.get(token);
  if (!p) {
    p = api.claim(token).then(
      (r) => {
        results.set(token, r);
        return r;
      },
      (e: unknown) => {
        inflight.delete(token);
        throw e;
      },
    );
    inflight.set(token, p);
  }
  return p;
}

type Phase =
  | { kind: "loading" }
  | { kind: "invalid"; code: ErrorCode }
  | { kind: "login" }
  | { kind: "claiming" }
  | { kind: "success"; result: ClaimResult }
  | { kind: "error"; code: ErrorCode };

export function ClaimPage() {
  const { token = "" } = useParams();
  const [phase, setPhase] = useState<Phase>({ kind: "loading" });
  const [store, setStore] = useState<StoreRef | null>(null);
  const [attempt, setAttempt] = useState(0);
  const resultHeading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    const ac = new AbortController();
    let alive = true;

    async function run() {
      const done = results.get(token);
      if (done) {
        setStore(done.store);
        setPhase({ kind: "success", result: done });
        return;
      }
      if (!TOKEN_RE.test(token)) {
        setPhase({ kind: "invalid", code: "TOKEN_INVALID" });
        return;
      }
      setPhase({ kind: "loading" });

      const [preview, me] = await Promise.allSettled([api.previewQr(token, ac.signal), api.me(ac.signal)]);
      if (!alive) return;

      if (preview.status === "fulfilled") {
        if (preview.value.store) setStore(preview.value.store);
        if (!preview.value.valid) {
          setPhase({ kind: "invalid", code: preview.value.reason ?? "TOKEN_INVALID" });
          return;
        }
      } else if (preview.reason instanceof ApiError && preview.reason.code.startsWith("TOKEN_")) {
        // Tolerate a backend that answers the preview with a 4xx instead of valid:false.
        setPhase({ kind: "invalid", code: preview.reason.code });
        return;
      }
      // Any other preview failure (network, rate limit) is non-fatal: claim decides.

      if (me.status === "rejected") {
        const code = errorCode(me.reason);
        setPhase(code === "UNAUTHORIZED" ? { kind: "login" } : { kind: "error", code });
        return;
      }

      setPhase({ kind: "claiming" });
      try {
        const result = await claimOnce(token);
        if (!alive) return;
        setStore(result.store);
        setPhase({ kind: "success", result });
      } catch (e) {
        if (!alive || isAbort(e)) return;
        const code = errorCode(e);
        if (code === "UNAUTHORIZED") setPhase({ kind: "login" });
        else if (code === "TOKEN_INVALID" || code === "TOKEN_EXPIRED" || code === "TOKEN_USED")
          setPhase({ kind: "invalid", code });
        else setPhase({ kind: "error", code });
      }
    }

    run().catch((e: unknown) => {
      if (alive && !isAbort(e)) setPhase({ kind: "error", code: errorCode(e) });
    });
    return () => {
      alive = false;
      ac.abort();
    };
  }, [token, attempt]);

  useEffect(() => {
    if (phase.kind !== "success") return;
    resultHeading.current?.focus();
    if (!vibrated.has(token)) {
      vibrated.add(token);
      try {
        navigator.vibrate?.([80, 40, 80]);
      } catch {
        /* unsupported */
      }
    }
  }, [phase.kind, token]);

  const title = store ? `${store.name} 스탬프 적립` : "스탬프 적립";

  let status: { tone: "info" | "success" | "error"; text: string };
  switch (phase.kind) {
    case "loading":
      status = { tone: "info", text: "QR을 확인하고 있어요…" };
      break;
    case "login":
      status = { tone: "info", text: "로그인하면 바로 적립돼요." };
      break;
    case "claiming":
      status = { tone: "info", text: "적립하고 있어요…" };
      break;
    case "success": {
      const r = phase.result;
      status = {
        tone: "success",
        text: `${r.store.name} 스탬프 ${r.count}/${r.goal} 적립 완료!${r.coupon_issued ? " 쿠폰이 발급됐어요." : ""}`,
      };
      break;
    }
    case "invalid":
    case "error":
      status = { tone: "error", text: ERROR_MESSAGES[phase.code] };
      break;
  }

  return (
    <article className="page claim" aria-busy={phase.kind === "loading" || phase.kind === "claiming"}>
      <h1 ref={resultHeading} tabIndex={-1}>
        {title}
      </h1>

      <LiveStatus tone={status.tone}>{status.text}</LiveStatus>

      {phase.kind === "login" && (
        <div className="stack">
          <KakaoLoginButton next={`/c/${token}`} onMockLoggedIn={() => setAttempt((n) => n + 1)} />
          <p className="hint">가입 절차 없이 카카오 계정으로 바로 적립돼요.</p>
        </div>
      )}

      {phase.kind === "success" && (
        <section className="card result" aria-label="적립 결과">
          <p className="big-count">
            <strong>{phase.result.count}</strong>
            <span aria-hidden="true"> / </span>
            <span className="sr-only">개 모음, 목표 </span>
            {phase.result.goal}
          </p>
          <StampGrid count={phase.result.count} goal={phase.result.goal} highlightLast />
          {phase.result.coupon_issued && (
            <p className="coupon-banner">
              <span aria-hidden="true">🎁 </span>
              <strong>축하해요! 쿠폰이 발급됐어요.</strong> 쿠폰함에서 확인하세요.
            </p>
          )}
          <Link className="btn btn-secondary" to="/">
            내 스탬프·쿠폰 보기
          </Link>
        </section>
      )}

      {phase.kind === "error" && isRetryable(phase.code) && (
        <button type="button" className="btn btn-primary" onClick={() => setAttempt((n) => n + 1)}>
          다시 시도
        </button>
      )}

      {(phase.kind === "invalid" || phase.kind === "error") && (
        <Link className="btn btn-secondary" to="/">
          홈으로
        </Link>
      )}
    </article>
  );
}
