import { useCallback, useEffect, useRef, useState } from "react";
import { api, type IssuanceRecord, type QrTokenStatus } from "../../api";
import { formatDate, isAbort } from "../../lib/messages";
import { formErrorMessage } from "../../lib/reason";
import { LiveStatus } from "../LiveStatus";
import { StateBadge } from "../StateBadge";
import type { PanelProps } from "./types";

const PAGE_SIZE = 20;

const STATUS_LABEL: Record<QrTokenStatus, string> = { issued: "대기 중", claimed: "적립 완료", expired: "만료" };

interface Props extends PanelProps {
  /** Changing this reloads the first page. */
  refreshKey: number;
}

export function LogPanel({ publicId, onAccessError, refreshKey }: Props) {
  const [rows, setRows] = useState<IssuanceRecord[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState<"first" | "more" | null>("first");
  const [error, setError] = useState("");
  // "더 보기" results show under the table, next to the button: above it they would push the rows down.
  const [moreNotice, setMoreNotice] = useState<{ tone: "info" | "error"; text: string }>({ tone: "info", text: "" });
  const request = useRef<AbortController | null>(null);

  /** Without `before` the list is replaced (first page / refresh). */
  const load = useCallback(
    async (before?: string) => {
      request.current?.abort();
      const ac = new AbortController();
      request.current = ac;
      setLoading(before ? "more" : "first");
      setError("");
      setMoreNotice({ tone: "info", text: "" });
      try {
        const page = await api.adminQrLog(publicId, { limit: PAGE_SIZE, before }, ac.signal);
        if (ac.signal.aborted) return;
        setRows((prev) => (before ? [...prev, ...page] : page));
        setHasMore(page.length === PAGE_SIZE);
        if (before) {
          setMoreNotice({ tone: "info", text: page.length ? `${page.length}건을 더 불러왔어요.` : "더 이상 기록이 없어요." });
        }
      } catch (e) {
        if (isAbort(e) || ac.signal.aborted || onAccessError(e)) return;
        if (before) setMoreNotice({ tone: "error", text: formErrorMessage(e) });
        else setError(formErrorMessage(e));
      } finally {
        if (request.current === ac) setLoading(null);
      }
    },
    [publicId, onAccessError],
  );

  useEffect(() => {
    void load();
    return () => request.current?.abort();
  }, [load, refreshKey]);

  return (
    <div>
      <button type="button" className="btn btn-secondary btn-small" onClick={() => void load()} disabled={loading !== null}>
        새로고침
      </button>
      <p className="hint">
        적립 고객은 이 매장에서만 쓰는 익명 번호예요. 같은 고객이 7일 안에 수동 적립을 3번 이상 받으면 ⚠ 표시가 떠요.
        잘못이라는 뜻은 아니니 사유와 함께 확인해 주세요.
      </p>
      <LiveStatus tone="error">{error}</LiveStatus>
      {loading && rows.length === 0 && <p className="hint">불러오는 중…</p>}
      {!loading && rows.length === 0 && !error && <p className="hint">발급 기록이 없어요.</p>}

      {rows.length > 0 && (
        // Focusable so keyboard users can scroll the table sideways on narrow screens.
        <div
          className="table-wrap refreshable"
          role="region"
          aria-label="발급 기록 표"
          aria-busy={loading === "first"}
          tabIndex={0}
        >
          <table>
            <caption className="sr-only">QR 발급 기록, 최신순</caption>
            <thead>
              <tr>
                <th scope="col">방식</th>
                <th scope="col">적립 고객</th>
                <th scope="col">사유</th>
                <th scope="col">발급자</th>
                <th scope="col">발급 시각</th>
                <th scope="col">상태</th>
                <th scope="col">적립 시각</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id}>
                  <td>
                    <StateBadge state={r.state} />
                  </td>
                  <td>
                    {r.claimed_by ? <span className="customer-code">#{r.claimed_by.code}</span> : "—"}
                    {r.claimed_by?.repeat_warning && (
                      <strong className="repeat-warning">
                        <span aria-hidden="true">⚠ </span>
                        <span className="sr-only">주의: </span>
                        7일간 수동 {r.claimed_by.manual_claims_7d}번째
                      </strong>
                    )}
                  </td>
                  <td className="cell-reason">{r.reason ?? "—"}</td>
                  <td>
                    {r.issued_by.kind === "key" ? "기기" : "점주"} · {r.issued_by.label}
                  </td>
                  <td>{formatDate(r.created_at)}</td>
                  <td>{STATUS_LABEL[r.status] ?? r.status}</td>
                  <td>{r.claimed_at ? formatDate(r.claimed_at) : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <LiveStatus tone={moreNotice.tone}>{moreNotice.text}</LiveStatus>
      {hasMore && (
        <button
          type="button"
          className="btn btn-secondary"
          onClick={() => void load(rows[rows.length - 1]?.id)}
          disabled={loading !== null}
        >
          {loading === "more" ? "불러오는 중…" : "더 보기"}
        </button>
      )}
    </div>
  );
}
