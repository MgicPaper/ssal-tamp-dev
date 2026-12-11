import { useEffect, useRef, useState, type FormEvent } from "react";
import { api } from "../../api";
import { formErrorMessage } from "../../lib/reason";
import type { PanelProps } from "./types";

interface Props extends PanelProps {
  storeName: string;
  onTransferred: () => void;
}

/** "점주 변경": hands this account's ownership to another member, after a confirmation. */
export function TransferSection({ publicId, storeName, onAccessError, onTransferred }: Props) {
  const [open, setOpen] = useState(false);
  const [newOwnerId, setNewOwnerId] = useState("");
  const [acknowledged, setAcknowledged] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const headingRef = useRef<HTMLHeadingElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const restoreFocus = useRef(false);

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
    setNewOwnerId("");
    setAcknowledged(false);
    setError("");
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (busy) return;
    const id = newOwnerId.trim();
    if (!id || !acknowledged) {
      setError(id ? "아래 확인란에 체크해주세요." : "새 점주의 ID를 입력해주세요.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      await api.adminTransferStore(publicId, id);
      onTransferred();
    } catch (err) {
      if (!onAccessError(err)) setError(formErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="danger-zone" aria-labelledby="transfer-h">
      <h3 id="transfer-h">점주 변경</h3>
      {!open ? (
        <button ref={triggerRef} type="button" className="btn btn-secondary" onClick={() => setOpen(true)}>
          다른 사람에게 매장 넘기기
        </button>
      ) : (
        <form
          className="card withdraw-confirm stack"
          aria-labelledby="transfer-confirm-h"
          noValidate
          onSubmit={submit}
          onKeyDown={(e) => {
            if (e.key === "Escape" && !busy) cancel();
          }}
        >
          <h4 id="transfer-confirm-h" ref={headingRef} tabIndex={-1}>
            <span aria-hidden="true">⚠️ </span>'{storeName}' 매장을 넘길까요?
          </h4>
          <ul>
            <li>
              <strong>넘기는 즉시 이 매장을 관리할 수 없어요.</strong> 되돌리려면 새 점주가 다시 넘겨줘야 해요.
            </li>
            <li>고객의 스탬프와 쿠폰, 발급 기록은 그대로 남아요.</li>
            <li>기기 키도 계속 작동해요. 새 점주가 기존 키를 폐기하고 새로 만드는 게 안전해요.</li>
          </ul>
          <label htmlFor="transfer-id">새 점주의 ID</label>
          <input
            id="transfer-id"
            value={newOwnerId}
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
            maxLength={64}
            aria-describedby="transfer-id-hint"
            onChange={(e) => setNewOwnerId(e.target.value)}
          />
          <p id="transfer-id-hint" className="hint field-hint">
            새 점주가 카카오로 로그인한 뒤 이 '점주 관리' 화면에서 '내 ID'를 복사해 보내주면 돼요.
          </p>
          <label className="check-row">
            <input type="checkbox" checked={acknowledged} disabled={busy} onChange={(e) => setAcknowledged(e.target.checked)} />
            <span>넘긴 뒤에는 내가 이 매장을 관리할 수 없다는 것을 확인했어요.</span>
          </label>
          {error && (
            <p className="error-text" role="alert">
              <span aria-hidden="true">⚠️ </span>
              {error}
            </p>
          )}
          <button type="submit" className="btn btn-danger" disabled={busy}>
            {busy ? "넘기는 중…" : "매장 넘기기"}
          </button>
          <button type="button" className="btn btn-secondary" onClick={cancel} disabled={busy}>
            취소
          </button>
        </form>
      )}
    </section>
  );
}
