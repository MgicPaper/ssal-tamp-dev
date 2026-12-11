import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api } from "../../api";
import { errorCode, errorMessage, isAbort } from "../../lib/messages";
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
  /** The owner's manual issuance switch; null until loaded. */
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [saving, setSaving] = useState(false);
  const [switchNotice, setSwitchNotice] = useState<{ tone: "info" | "error"; text: string }>({ tone: "info", text: "" });

  const loadSettings = useCallback(
    async (signal?: AbortSignal) => {
      setSwitchNotice({ tone: "info", text: "" });
      try {
        setEnabled((await api.adminSettings(publicId, signal)).manual_issue_enabled);
      } catch (err) {
        if (isAbort(err) || signal?.aborted || onAccessError(err)) return;
        setSwitchNotice({ tone: "error", text: errorMessage(err) });
      }
    },
    [publicId, onAccessError],
  );

  useEffect(() => {
    const ac = new AbortController();
    void loadSettings(ac.signal);
    return () => ac.abort();
  }, [loadSettings]);

  async function toggle(next: boolean) {
    setSaving(true);
    setSwitchNotice({ tone: "info", text: "" });
    try {
      const saved = await api.adminUpdateSettings(publicId, { manual_issue_enabled: next });
      setEnabled(saved.manual_issue_enabled);
      setError("");
      setSwitchNotice({ tone: "info", text: saved.manual_issue_enabled ? "수동 발급을 켰어요." : "수동 발급을 껐어요." });
    } catch (err) {
      if (!onAccessError(err)) setSwitchNotice({ tone: "error", text: formErrorMessage(err) });
    } finally {
      setSaving(false);
    }
  }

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
      if (errorCode(err) === "MANUAL_DISABLED") {
        // Switched off in another tab or device.
        setEnabled(false);
        setSwitchNotice({ tone: "error", text: "수동 발급이 꺼져 있어요. 다시 켜면 발급할 수 있어요." });
      } else if (!onAccessError(err)) setError(formErrorMessage(err));
    } finally {
      setIssuing(false);
    }
  }

  const live = qrLiveStatus(session, error);

  return (
    <div>
      {enabled === null ? (
        switchNotice.tone === "error" ? (
          <button type="button" className="btn btn-secondary btn-small" onClick={() => void loadSettings()}>
            다시 시도
          </button>
        ) : (
          <p className="hint">불러오는 중…</p>
        )
      ) : (
        <label className="choice switch">
          <input
            type="checkbox"
            role="switch"
            checked={enabled}
            // Not `disabled` while saving: that would drop keyboard focus.
            aria-disabled={saving}
            aria-describedby="manual-switch-desc"
            onChange={(e) => {
              if (!saving) void toggle(e.target.checked);
            }}
          />
          <span>
            <strong>수동 발급 {enabled ? "켜짐" : "꺼짐"}</strong>
            <span id="manual-switch-desc" className="hint choice-desc">
              {enabled
                ? "끄면 매장 기기와 이 화면에서 수동 QR을 발급할 수 없어요."
                : "매장 기기와 이 화면 모두 수동 QR을 발급할 수 없어요. 자동 발급은 그대로 돼요."}
            </span>
          </span>
        </label>
      )}
      <LiveStatus tone={switchNotice.tone}>{switchNotice.text}</LiveStatus>

      {enabled && (
        <form className="stack" onSubmit={issue} noValidate>
          <ReasonField value={reason} onChange={setReason} />
          <button type="submit" className="btn btn-primary btn-xl" disabled={issuing}>
            {issuing ? "발급 중…" : session.status === "issued" ? "새 수동 QR 발급" : "수동 QR 발급"}
          </button>
        </form>
      )}
      <LiveStatus tone={live.tone}>{live.text}</LiveStatus>
      <IssuedQr session={session} />
    </div>
  );
}
