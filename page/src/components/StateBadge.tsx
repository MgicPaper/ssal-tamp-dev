import type { QrState } from "../api";

const LABEL: Record<QrState, string> = { auto: "자동", manual: "수동" };

/** 자동/수동, distinguished by text and border style rather than colour. */
export function StateBadge({ state }: { state: QrState }) {
  return <span className={`badge badge-state-${state}`}>{LABEL[state] ?? state}</span>;
}
