import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, COOLDOWN_MAX_SEC, STAMP_GOAL_MAX, STORE_NAME_MAX, type StoreSettings } from "../../api";
import { errorMessage, isAbort } from "../../lib/messages";
import { formErrorMessage } from "../../lib/reason";
import { LiveStatus } from "../LiveStatus";
import { TransferSection } from "./TransferSection";
import type { PanelProps } from "./types";

interface Props extends PanelProps {
  storeName: string;
  onRenamed: (name: string) => void;
  /** 204: this account no longer owns the store. */
  onTransferred: () => void;
}

const UNITS = [
  { sec: 3600, label: "시간" },
  { sec: 60, label: "분" },
  { sec: 1, label: "초" },
] as const;

/** The largest unit that shows the value as a whole number (600 -> 10분). */
function splitCooldown(sec: number): { amount: string; unit: number } {
  const unit = sec === 0 ? 60 : UNITS.find((u) => sec % u.sec === 0)!.sec;
  return { amount: String(sec / unit), unit };
}

/** Whole number from a text field, or null. */
function parseWhole(text: string): number | null {
  const t = text.trim();
  return /^\d{1,9}$/.test(t) ? Number(t) : null;
}

export function SettingsPanel({ publicId, storeName, onAccessError, onRenamed, onTransferred }: Props) {
  const [saved, setSaved] = useState<StoreSettings | null>(null);
  const [name, setName] = useState("");
  const [goal, setGoal] = useState("");
  const [cooldown, setCooldown] = useState({ amount: "", unit: 60 });
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ tone: "info" | "success" | "error"; text: string }>({ tone: "info", text: "" });

  const show = useCallback((s: StoreSettings) => {
    setSaved(s);
    setName(s.name);
    setGoal(String(s.stamp_goal));
    setCooldown(splitCooldown(s.cooldown_sec));
  }, []);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      setNotice({ tone: "info", text: "" });
      try {
        show(await api.adminSettings(publicId, signal));
      } catch (err) {
        if (isAbort(err) || signal?.aborted || onAccessError(err)) return;
        setNotice({ tone: "error", text: errorMessage(err) });
      }
    },
    [publicId, onAccessError, show],
  );

  useEffect(() => {
    const ac = new AbortController();
    void load(ac.signal);
    return () => ac.abort();
  }, [load]);

  const newName = name.trim();
  const nameLength = [...newName].length;
  const newGoal = parseWhole(goal);
  const amount = parseWhole(cooldown.amount);
  const newCooldown = amount === null ? null : amount * cooldown.unit;

  const nameBad = nameLength < 1 || nameLength > STORE_NAME_MAX;
  const goalBad = newGoal === null || newGoal < 1 || newGoal > STAMP_GOAL_MAX;
  const cooldownBad = newCooldown === null || newCooldown > COOLDOWN_MAX_SEC;

  async function save(e: FormEvent) {
    e.preventDefault();
    if (!saved || busy) return;
    const problem = nameBad
      ? `매장 이름은 1~${STORE_NAME_MAX}자로 입력해주세요.`
      : goalBad
        ? `목표 개수는 1~${STAMP_GOAL_MAX} 사이의 숫자로 입력해주세요.`
        : cooldownBad
          ? "재적립 대기 시간은 0부터 7일까지 숫자로 입력해주세요."
          : null;
    if (problem) {
      setNotice({ tone: "error", text: problem });
      return;
    }
    // Only what changed, so a setting edited elsewhere meanwhile is not overwritten.
    const change: Partial<StoreSettings> = {};
    if (newName !== saved.name) change.name = newName;
    if (newGoal !== saved.stamp_goal) change.stamp_goal = newGoal!;
    if (newCooldown !== saved.cooldown_sec) change.cooldown_sec = newCooldown!;
    if (Object.keys(change).length === 0) {
      setNotice({ tone: "info", text: "바뀐 내용이 없어요." });
      return;
    }
    setBusy(true);
    setNotice({ tone: "info", text: "" });
    try {
      const res = await api.adminUpdateSettings(publicId, change);
      show(res);
      onRenamed(res.name);
      setNotice({ tone: "success", text: "매장 설정을 저장했어요." });
    } catch (err) {
      if (!onAccessError(err)) setNotice({ tone: "error", text: formErrorMessage(err) });
    } finally {
      setBusy(false);
    }
  }

  if (!saved) {
    return (
      <div>
        <LiveStatus tone={notice.tone}>{notice.text}</LiveStatus>
        {notice.tone === "error" ? (
          <button type="button" className="btn btn-secondary btn-small" onClick={() => void load()}>
            다시 시도
          </button>
        ) : (
          <p className="hint">불러오는 중…</p>
        )}
      </div>
    );
  }

  return (
    <div>
      <form className="stack" onSubmit={save} noValidate>
        <label htmlFor="set-name">매장 이름</label>
        <input id="set-name" value={name} autoComplete="off" aria-invalid={nameBad} onChange={(e) => setName(e.target.value)} />

        <label htmlFor="set-goal">쿠폰까지 스탬프 개수</label>
        <input
          id="set-goal"
          inputMode="numeric"
          autoComplete="off"
          value={goal}
          aria-invalid={goalBad}
          aria-describedby="set-goal-hint"
          onChange={(e) => setGoal(e.target.value)}
        />
        <p id="set-goal-hint" className="hint field-hint">
          1~{STAMP_GOAL_MAX}개. 고객이 모은 스탬프는 그대로예요. 개수를 줄여서 이미 다 모은 고객은 다음 적립 때 쿠폰을 받아요.
        </p>

        <label htmlFor="set-cooldown">재적립 대기 시간</label>
        <div className="amount-unit">
          <input
            id="set-cooldown"
            inputMode="numeric"
            autoComplete="off"
            value={cooldown.amount}
            aria-invalid={cooldownBad}
            aria-describedby="set-cooldown-hint"
            onChange={(e) => setCooldown((c) => ({ ...c, amount: e.target.value }))}
          />
          <select
            aria-label="재적립 대기 시간 단위"
            value={cooldown.unit}
            onChange={(e) => setCooldown((c) => ({ ...c, unit: Number(e.target.value) }))}
          >
            {UNITS.map((u) => (
              <option key={u.sec} value={u.sec}>
                {u.label}
              </option>
            ))}
          </select>
        </div>
        <p id="set-cooldown-hint" className="hint field-hint">
          같은 고객이 다시 적립할 수 있을 때까지의 시간이에요. 0이면 제한이 없어요. 최대 7일.
        </p>

        <button type="submit" className="btn btn-primary" disabled={busy}>
          {busy ? "저장 중…" : "저장"}
        </button>
      </form>
      <LiveStatus tone={notice.tone}>{notice.text}</LiveStatus>

      <TransferSection publicId={publicId} storeName={storeName} onAccessError={onAccessError} onTransferred={onTransferred} />
    </div>
  );
}
