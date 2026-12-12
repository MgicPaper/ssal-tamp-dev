import { useEffect, useState } from "react";
import { api, type StoreStats } from "../../api";
import { isAbort } from "../../lib/messages";
import { formErrorMessage } from "../../lib/reason";
import { LiveStatus } from "../LiveStatus";
import type { PanelProps } from "./types";

const DAYS = [7, 30];

export function StatsPanel({ publicId, onAccessError }: PanelProps) {
  const [days, setDays] = useState(7);
  // The previous period stays on screen while the next one loads, so the page keeps its height.
  const [stats, setStats] = useState<StoreStats | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);

  useEffect(() => {
    const ac = new AbortController();
    setLoading(true);
    setError("");
    api.adminStats(publicId, days, ac.signal).then(
      (data) => {
        setStats(data);
        setLoading(false);
      },
      (e: unknown) => {
        if (isAbort(e) || onAccessError(e)) return;
        // Never leave another period's numbers next to an error.
        setStats(null);
        setLoading(false);
        setError(formErrorMessage(e));
      },
    );
    return () => ac.abort();
  }, [publicId, days, reload, onAccessError]);

  const summary = stats
    ? `최근 ${stats.days}일: 발급 ${stats.issued.auto + stats.issued.manual}건, 적립 ${stats.claimed.auto + stats.claimed.manual}건, 쿠폰 ${stats.coupons_issued}장`
    : "";

  return (
    <div>
      <fieldset className="choice-group">
        <legend>기간</legend>
        {DAYS.map((d) => (
          <label key={d} className="choice">
            <input type="radio" name="stats-days" checked={days === d} onChange={() => setDays(d)} />
            <span>최근 {d}일</span>
          </label>
        ))}
      </fieldset>

      <LiveStatus tone={error ? "error" : "info"}>{error || summary}</LiveStatus>
      {error && (
        <button type="button" className="btn btn-secondary" onClick={() => setReload((n) => n + 1)}>
          다시 시도
        </button>
      )}
      {!error && !stats && <p className="hint">불러오는 중…</p>}

      {stats && (
        <div className="refreshable" aria-busy={loading}>
          <div className="table-wrap">
            <table className="stats-table">
              <caption className="sr-only">최근 {stats.days}일 발급 방식별 발급·적립 건수</caption>
              <thead>
                <tr>
                  <th scope="col">방식</th>
                  <th scope="col">발급</th>
                  <th scope="col">적립</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <th scope="row">자동</th>
                  <td>{stats.issued.auto}</td>
                  <td>{stats.claimed.auto}</td>
                </tr>
                <tr>
                  <th scope="row">수동</th>
                  <td>{stats.issued.manual}</td>
                  <td>{stats.claimed.manual}</td>
                </tr>
                <tr className="total-row">
                  <th scope="row">합계</th>
                  <td>{stats.issued.auto + stats.issued.manual}</td>
                  <td>{stats.claimed.auto + stats.claimed.manual}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p className="card">
            발급된 쿠폰 <strong>{stats.coupons_issued}장</strong>
          </p>
        </div>
      )}
    </div>
  );
}
