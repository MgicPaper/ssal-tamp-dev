import { useEffect, useId, useRef, useState } from "react";
import { api } from "../api";
import { errorCode, errorMessage } from "../lib/messages";

interface Props {
  /** 204: the server deleted the account and cleared the session cookie. */
  onWithdrawn: () => void;
  /** 401 while withdrawing: the session is already gone; re-check /api/auth/me. */
  onSessionLost: () => void;
}

/**
 * "회원 탈퇴" with an explicit confirmation step. Irreversible on the server
 * (ARCHITECTURE.md 3-1 회원 탈퇴): stamps, coupons and store memberships are deleted and logging
 * in again creates a new account from zero.
 */
export function WithdrawSection({ onWithdrawn, onSessionLost }: Props) {
  const [open, setOpen] = useState(false);
  const [acknowledged, setAcknowledged] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const headingRef = useRef<HTMLHeadingElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const restoreFocus = useRef(false);
  const headingId = useId();
  const descId = useId();
  const checkId = useId();

  useEffect(() => {
    if (open) headingRef.current?.focus();
    else if (restoreFocus.current) {
      restoreFocus.current = false;
      triggerRef.current?.focus();
    }
  }, [open]);

  function cancel() {
    restoreFocus.current = true;
    setOpen(false);
    setAcknowledged(false);
    setError("");
  }

  async function confirm() {
    if (!acknowledged || busy) return;
    setBusy(true);
    setError("");
    try {
      await api.withdraw();
      onWithdrawn();
    } catch (e) {
      if (errorCode(e) === "UNAUTHORIZED") onSessionLost();
      else setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="danger-zone" aria-labelledby={`${headingId}-zone`}>
      <h2 id={`${headingId}-zone`}>계정</h2>
      {!open ? (
        <button ref={triggerRef} type="button" className="btn btn-secondary" onClick={() => setOpen(true)}>
          회원 탈퇴
        </button>
      ) : (
        <div
          className="card withdraw-confirm stack"
          role="group"
          aria-labelledby={headingId}
          aria-describedby={descId}
          onKeyDown={(e) => {
            if (e.key === "Escape" && !busy) cancel();
          }}
        >
          <h3 id={headingId} ref={headingRef} tabIndex={-1}>
            <span aria-hidden="true">⚠️ </span>정말 탈퇴하시겠어요?
          </h3>
          <div id={descId}>
            <p>
              <strong>탈퇴는 되돌릴 수 없어요.</strong>
            </p>
            <ul>
              <li>모은 스탬프와 쿠폰이 모두 영구 삭제돼요. 사용하지 않은 쿠폰도 사라져요.</li>
              <li>같은 카카오 계정으로 다시 로그인해도 새 계정으로 0개부터 시작해요.</li>
              <li>
                매장 관리 권한(점주·직원으로 등록된 정보)도 삭제돼요. 탈퇴 후에는 매장관리 화면에 들어갈 수 없고,
                다시 가입해도 권한이 돌아오지 않아요.
              </li>
              <li>카카오 계정 연결도 함께 끊어져요.</li>
            </ul>
          </div>
          <label className="check-row" htmlFor={checkId}>
            <input
              id={checkId}
              type="checkbox"
              checked={acknowledged}
              onChange={(e) => setAcknowledged(e.target.checked)}
              disabled={busy}
            />
            <span>스탬프, 쿠폰, 매장 관리 권한이 영구 삭제되는 것을 확인했어요.</span>
          </label>
          {error && (
            <p className="error-text" role="alert">
              <span aria-hidden="true">⚠️ </span>
              {error}
            </p>
          )}
          <button type="button" className="btn btn-danger" onClick={confirm} disabled={!acknowledged || busy}>
            {busy ? "탈퇴 처리 중…" : "영구 탈퇴하기"}
          </button>
          <button type="button" className="btn btn-secondary" onClick={cancel} disabled={busy}>
            취소
          </button>
        </div>
      )}
    </section>
  );
}
