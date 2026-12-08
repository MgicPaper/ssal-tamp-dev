import { useState, type FormEvent } from "react";
import { api } from "../../api";
import { formErrorMessage, reasonProblem } from "../../lib/reason";
import { qrLiveStatus, useQrSession } from "../../lib/useQrSession";
import { IssuedQr } from "../IssuedQr";
import { LiveStatus } from "../LiveStatus";
import { ReasonField } from "../ReasonField";
import type { PanelProps } from "./types";

interface Props extends PanelProps {
  /** The issued QR turned claimed or expired, so its log row changed. */
  onSettled: () => void;
}

export function ManualQrPanel({ publicId, onAccessError, onSettled }: Props) {
  const [reason, setReason] = useState("");
  const [issuing, setIssuing] = useState(false);
  const [error, setError] = useState("");
  const session = useQrSession(onAccessError, onSettled);

  async function issue(e: FormEvent) {
    e.preventDefault();
    const problem = reasonProblem(reason);
    if (problem) {
      setError(problem);
      return;
    }
    setIssuing(true);
    setError("");
    session.clearError();
    try {
      const res = await api.adminIssueQr(publicId, reason.trim());
      session.start(res, (signal) => api.adminQrState(publicId, res.id, signal));
      setReason("");
    } catch (err) {
      if (!onAccessError(err)) setError(formErrorMessage(err));
    } finally {
      setIssuing(false);
    }
  }

  const live = qrLiveStatus(session, error);

  return (
    <div>
      <form className="stack" onSubmit={issue} noValidate>
        <ReasonField value={reason} onChange={setReason} />
        <button type="submit" className="btn btn-primary btn-xl" disabled={issuing}>
          {issuing ? "발급 중…" : session.status === "issued" ? "새 수동 QR 발급" : "수동 QR 발급"}
        </button>
      </form>
      <LiveStatus tone={live.tone}>{live.text}</LiveStatus>
      <IssuedQr session={session} />
    </div>
  );
}
