import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, IS_MOCK, type QrState } from "../api";
import { IssuedQr } from "../components/IssuedQr";
import { LiveStatus } from "../components/LiveStatus";
import { ReasonField } from "../components/ReasonField";
import { isAbort } from "../lib/messages";
import { formErrorMessage, reasonProblem } from "../lib/reason";
import { qrLiveStatus, useQrSession } from "../lib/useQrSession";

const CHOICES: { value: QrState; title: string; description: string }[] = [
  { value: "auto", title: "자동", description: "결제할 때 바로 발급" },
  { value: "manual", title: "수동", description: "직접 발급, 사유 필요" },
];

// Last choice for this tab, in memory only: survives in-app navigation, resets on reload.
let lastChoice: QrState = "auto";

export function StorePage() {
  // Demo only: the key lives in React state (memory) and is never persisted.
  const [storeKey, setStoreKey] = useState("");
  const [choice, setChoice] = useState<QrState>(lastChoice);
  const [reason, setReason] = useState("");
  const [issuing, setIssuing] = useState(false);
  const [error, setError] = useState("");
  const issueAbort = useRef<AbortController | null>(null);
  const session = useQrSession();

  useEffect(() => () => issueAbort.current?.abort(), []);

  function choose(value: QrState) {
    lastChoice = value;
    setChoice(value);
    setError("");
  }

  async function issue(e: FormEvent) {
    e.preventDefault();
    const key = storeKey.trim();
    const problem = !key ? "업체 키를 입력해주세요." : choice === "manual" ? reasonProblem(reason) : null;
    if (problem) {
      setError(problem);
      return;
    }
    issueAbort.current?.abort();
    const ac = new AbortController();
    issueAbort.current = ac;
    setIssuing(true);
    setError("");
    session.clearError();
    try {
      const res = await api.issueQrToken(key, choice, choice === "manual" ? reason.trim() : null, ac.signal);
      // The key used to issue is the one that polls: editing the field later changes nothing.
      session.start(res, (signal) => api.getQrTokenState(key, res.id, signal));
      // A reason describes one issuance; do not let it be recorded again by accident.
      setReason("");
    } catch (err) {
      if (!isAbort(err)) setError(formErrorMessage(err));
    } finally {
      if (issueAbort.current === ac) setIssuing(false);
    }
  }

  const live = qrLiveStatus(session, error);

  return (
    <div className="page store">
      <h1>매장용 적립 QR</h1>
      <p className="demo-note">
        <strong>데모 페이지</strong> — 업체 키는 이 탭의 메모리에만 보관되고 저장되지 않아요. 새로고침하면 다시 입력해야 해요.
        {IS_MOCK && " (모의 모드: 아무 키나 입력, 'invalid'는 실패)"}
      </p>

      <form className="stack" onSubmit={issue} noValidate>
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

        <fieldset className="choice-group">
          <legend>발급 방식</legend>
          {CHOICES.map((c) => (
            <label key={c.value} className="choice">
              <input
                type="radio"
                name="issue-state"
                value={c.value}
                checked={choice === c.value}
                onChange={() => choose(c.value)}
              />
              <span>
                <strong>{c.title}</strong>
                <span className="hint choice-desc">{c.description}</span>
              </span>
            </label>
          ))}
        </fieldset>

        {choice === "manual" && <ReasonField value={reason} onChange={setReason} />}

        <button type="submit" className="btn btn-primary btn-xl" disabled={issuing}>
          {issuing
            ? "발급 중…"
            : `${session.status === "issued" ? "새 " : ""}${choice === "manual" ? "수동" : "자동"} 적립 QR 발급`}
        </button>
      </form>

      <LiveStatus tone={live.tone}>{live.text}</LiveStatus>

      <IssuedQr session={session} />
    </div>
  );
}
