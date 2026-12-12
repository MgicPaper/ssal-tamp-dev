import { useState, type KeyboardEvent } from "react";
import { KeysPanel } from "./KeysPanel";
import { LogPanel } from "./LogPanel";
import { ManualQrPanel } from "./ManualQrPanel";
import { SettingsPanel } from "./SettingsPanel";
import { StatsPanel } from "./StatsPanel";
import type { PanelProps } from "./types";

const TABS = [
  { id: "keys", label: "기기 키" },
  { id: "qr", label: "수동 QR 발급" },
  { id: "log", label: "발급 기록" },
  { id: "stats", label: "통계" },
  { id: "settings", label: "매장 설정" },
] as const;

type TabId = (typeof TABS)[number]["id"];

interface Props extends PanelProps {
  storeName: string;
  onRenamed: (name: string) => void;
  onTransferred: () => void;
}

/** Tabbed management of one store. Mount with `key={publicId}` so state never leaks across stores. */
export function StoreAdmin({ storeName, onRenamed, onTransferred, ...props }: Props) {
  const [active, setActive] = useState<TabId>("keys");
  // Bumped when a manual QR settles, so an open log reloads once.
  const [logVersion, setLogVersion] = useState(0);

  function onKeyDown(e: KeyboardEvent<HTMLDivElement>) {
    const i = TABS.findIndex((t) => t.id === active);
    const next =
      e.key === "ArrowRight"
        ? (i + 1) % TABS.length
        : e.key === "ArrowLeft"
          ? (i - 1 + TABS.length) % TABS.length
          : e.key === "Home"
            ? 0
            : e.key === "End"
              ? TABS.length - 1
              : null;
    if (next === null) return;
    e.preventDefault();
    const id = TABS[next]!.id;
    setActive(id);
    document.getElementById(`tab-${id}`)?.focus();
  }

  return (
    <>
      <div className="tabs" role="tablist" aria-label="매장 관리 메뉴" onKeyDown={onKeyDown}>
        {TABS.map((t) => (
          <button
            key={t.id}
            id={`tab-${t.id}`}
            type="button"
            role="tab"
            className="tab"
            aria-selected={active === t.id}
            aria-controls={`panel-${t.id}`}
            tabIndex={active === t.id ? 0 : -1}
            onClick={() => setActive(t.id)}
          >
            {t.label}
          </button>
        ))}
      </div>

      {/* Keeps its height while a panel is short or loading, so a tab switch never moves the page. */}
      <div className="tab-panels">
        {TABS.map((t) => (
          <div key={t.id} id={`panel-${t.id}`} role="tabpanel" aria-labelledby={`tab-${t.id}`} hidden={active !== t.id}>
            {/* Keys and QR stay mounted so the one-time key and a live QR survive tab switches. */}
            {t.id === "keys" && <KeysPanel {...props} />}
            {t.id === "qr" && <ManualQrPanel {...props} onSettled={() => setLogVersion((n) => n + 1)} />}
            {/* Log and stats mount on demand so they are fresh each time. */}
            {t.id === "log" && active === "log" && <LogPanel {...props} refreshKey={logVersion} />}
            {t.id === "settings" && active === "settings" && (
              <SettingsPanel {...props} storeName={storeName} onRenamed={onRenamed} onTransferred={onTransferred} />
            )}
            {t.id === "stats" && active === "stats" && <StatsPanel {...props} />}
          </div>
        ))}
      </div>
    </>
  );
}
