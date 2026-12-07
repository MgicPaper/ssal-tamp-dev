import type { ReactNode } from "react";

export type Tone = "info" | "success" | "error";

const ICON: Record<Tone, string> = { info: "ℹ️", success: "✅", error: "⚠️" };
const LABEL: Record<Tone, string> = { info: "안내", success: "완료", error: "오류" };

interface Props {
  tone: Tone;
  children?: ReactNode;
}

/**
 * Always-mounted polite live region so screen readers announce every change.
 * Status is conveyed by icon + text label + border style, never colour alone.
 */
export function LiveStatus({ tone, children }: Props) {
  const empty = children === undefined || children === null || children === "";
  return (
    <div className={`status status-${tone}${empty ? " status-empty" : ""}`} role="status" aria-live="polite" aria-atomic="true">
      {!empty && (
        <>
          <span className="status-icon" aria-hidden="true">
            {ICON[tone]}
          </span>
          <span className="sr-only">{LABEL[tone]}: </span>
          <span>{children}</span>
        </>
      )}
    </div>
  );
}
