import { IS_MOCK, type QrState } from "../api";
import { mockSimulateScan } from "../api/mock";
import { formatDate } from "../lib/messages";
import type { QrSession } from "../lib/useQrSession";
import { QrCode } from "./QrCode";
import { StateBadge } from "./StateBadge";

function formatRemaining(ms: number): string {
  const s = Math.max(0, Math.ceil(ms / 1000));
  return `${Math.floor(s / 60)}분 ${String(s % 60).padStart(2, "0")}초`;
}

function IssueState({ state }: { state: QrState }) {
  return (
    <p className="qr-state">
      발급 방식 <StateBadge state={state} />
    </p>
  );
}

/** The issued QR with countdown, or its "적립 완료" / "QR 만료" result. */
export function IssuedQr({ session }: { session: QrSession }) {
  const { qr, status, claimedAt, remaining } = session;
  if (!qr) return null;

  if (status === "claimed") {
    return (
      <section className="card claimed-banner" aria-label="적립 결과">
        <p className="claimed-big">
          <span aria-hidden="true">✅ </span>적립 완료
        </p>
        <IssueState state={qr.state} />
        {claimedAt && <p className="hint">{formatDate(claimedAt)}</p>}
      </section>
    );
  }

  if (status === "expired") {
    return (
      <section className="card expired-banner" aria-label="QR 만료">
        <p className="claimed-big">
          <span aria-hidden="true">⌛ </span>QR 만료
        </p>
        <IssueState state={qr.state} />
      </section>
    );
  }

  if (status !== "issued") return null;

  return (
    <section className="card qr-card" aria-label="적립 QR">
      <IssueState state={qr.state} />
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
  );
}
