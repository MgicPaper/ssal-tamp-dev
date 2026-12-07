import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router";
import { api, ApiError, type ClaimResult, type ErrorCode, type StoreRef } from "../api";
import { DevLoginPanel } from "../components/DevLoginPanel";
import { KakaoLoginButton } from "../components/KakaoLoginButton";
import { LiveStatus } from "../components/LiveStatus";
import { StampGrid } from "../components/StampGrid";
import { ERROR_MESSAGES, errorCode, errorMessage, isAbort, isRetryable } from "../lib/messages";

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
  | { kind: "invalid"; code: ErrorCode; message: string; offerLogin?: boolean }
  | { kind: "login" }
  | { kind: "claiming" }
  | { kind: "success"; result: ClaimResult }
  | { kind: "error"; code: ErrorCode; message: string };

function invalid(code: ErrorCode): Phase {
  return { kind: "invalid", code, message: ERROR_MESSAGES[code] };
}

function failed(err: unknown): Phase {
  return { kind: "error", code: errorCode(err), message: errorMessage(err) };
}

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
        setPhase(invalid("TOKEN_INVALID"));
        return;
      }
      setPhase({ kind: "loading" });

      const [preview, me] = await Promise.allSettled([api.previewQr(token, ac.signal), api.me(ac.signal)]);
      if (!alive) return;

      let previewReason: ErrorCode | null = null;
      if (preview.status === "fulfilled") {
        if (preview.value.store) setStore(preview.value.store);
        if (!preview.value.valid) previewReason = preview.value.reason ?? "TOKEN_INVALID";
      } else if (preview.reason instanceof ApiError && preview.reason.code.startsWith("TOKEN_")) {
        // Tolerate a backend that answers the preview with a 4xx instead of valid:false.
        previewReason = preview.reason.code;
      }
      // Any other preview failure (network, rate limit) is non-fatal: claim decides.

      const loggedIn = me.status === "fulfilled";
      // TOKEN_USED may be *our own* earlier claim (e.g. reload after success):
      // claim is idempotent for the same user, so a logged-in user still claims
      // and the server answers 200 (ours) or TOKEN_USED (someone else's).
      if (previewReason && !(previewReason === "TOKEN_USED" && loggedIn)) {
        // Logged out + TOKEN_USED: it may be this user's own claim from another
        // browser/session, so offer login to see the (idempotent) result.
        const loggedOut = me.status === "rejected" && errorCode(me.reason) === "UNAUTHORIZED";
        setPhase({
          kind: "invalid",
          code: previewReason,
          message: ERROR_MESSAGES[previewReason],
          offerLogin: previewReason === "TOKEN_USED" && loggedOut,
        });
        return;
      }

      if (me.status === "rejected") {
        setPhase(errorCode(me.reason) === "UNAUTHORIZED" ? { kind: "login" } : failed(me.reason));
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
        else if (code === "TOKEN_INVALID" || code === "TOKEN_EXPIRED" || code === "TOKEN_USED") setPhase(invalid(code));
        else setPhase(failed(e));
      }
    }

    run().catch((e: unknown) => {
      if (alive && !isAbort(e)) setPhase(failed(e));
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
        text: r.coupon_issued
          ? `${r.store.name} 스탬프 ${r.goal}개를 모두 모았어요! 쿠폰이 발급됐어요. 새 카드는 ${r.count}/${r.goal}이에요.`
          : `${r.store.name} 스탬프 ${r.count}/${r.goal} 적립 완료!`,
      };
      break;
    }
    case "invalid":
    case "error":
      status = { tone: "error", text: phase.message };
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
          <DevLoginPanel onLoggedIn={() => setAttempt((n) => n + 1)} />
          <p className="hint">가입 절차 없이 카카오 계정으로 바로 적립돼요.</p>
        </div>
      )}

      {phase.kind === "success" && phase.result.coupon_issued && (
        <>
          {/* count is the post-reset value: show the completed card first, then the new one. */}
          <section className="card result result-complete" aria-label="완성한 스탬프 카드">
            <p className="big-count">
              <strong>{phase.result.goal}</strong>
              <span aria-hidden="true"> / </span>
              <span className="sr-only">개 모음, 목표 </span>
              {phase.result.goal}
            </p>
            <StampGrid count={phase.result.goal} goal={phase.result.goal} highlightLast />
            <p className="coupon-banner">
              <span className="coupon-burst" aria-hidden="true">
                🎉🎁🎉
              </span>
              <strong>축하해요! 쿠폰이 발급됐어요.</strong> 쿠폰함에서 확인하세요.
            </p>
          </section>
          <section className="card result result-next" aria-label="새 스탬프 카드">
            <h2 className="result-next-h">새 카드</h2>
            <p className="big-count">
              <strong>{phase.result.count}</strong>
              <span aria-hidden="true"> / </span>
              <span className="sr-only">개 모음, 목표 </span>
              {phase.result.goal}
            </p>
            <StampGrid count={phase.result.count} goal={phase.result.goal} highlightLast />
            <Link className="btn btn-secondary" to="/">
              내 스탬프·쿠폰 보기
            </Link>
          </section>
        </>
      )}

      {phase.kind === "success" && !phase.result.coupon_issued && (
        <section className="card result" aria-label="적립 결과">
          <p className="big-count">
            <strong>{phase.result.count}</strong>
            <span aria-hidden="true"> / </span>
            <span className="sr-only">개 모음, 목표 </span>
            {phase.result.goal}
          </p>
          <StampGrid count={phase.result.count} goal={phase.result.goal} highlightLast />
          <Link className="btn btn-secondary" to="/">
            내 스탬프·쿠폰 보기
          </Link>
        </section>
      )}

      {phase.kind === "invalid" && phase.offerLogin && (
        <div className="stack">
          <p className="hint">직접 적립하신 QR이라면 로그인해서 적립 결과를 확인할 수 있어요.</p>
          <KakaoLoginButton next={`/c/${token}`} onMockLoggedIn={() => setAttempt((n) => n + 1)} />
          <DevLoginPanel onLoggedIn={() => setAttempt((n) => n + 1)} />
        </div>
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
