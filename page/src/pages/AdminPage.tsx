import { useCallback, useEffect, useRef, useState } from "react";
import { api, IS_MOCK, type AdminStore, type Me } from "../api";
import { mockRevokeMembership } from "../api/mock";
import { StoreAdmin } from "../components/admin/StoreAdmin";
import { CopyButton } from "../components/CopyButton";
import { DevLoginPanel } from "../components/DevLoginPanel";
import { KakaoLoginButton } from "../components/KakaoLoginButton";
import { LiveStatus } from "../components/LiveStatus";
import { errorCode, errorMessage, isAbort } from "../lib/messages";

type View =
  | { state: "loading" }
  | { state: "guest" }
  | { state: "error"; message: string }
  | { state: "ok"; me: Me; stores: AdminStore[] };

const NO_ACCESS = "접근 권한이 없는 매장이에요. 매장 목록으로 돌아왔어요.";

export function AdminPage() {
  const [view, setView] = useState<View>({ state: "loading" });
  const [selected, setSelected] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [notice, setNotice] = useState<{ tone: "info" | "error"; text: string }>({ tone: "info", text: "" });
  const [loggingOut, setLoggingOut] = useState(false);
  const headingRef = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    const ac = new AbortController();
    setView({ state: "loading" });
    (async () => {
      try {
        const me = await api.me(ac.signal);
        const stores = await api.adminStores(ac.signal);
        setView({ state: "ok", me, stores });
      } catch (e) {
        if (isAbort(e) || ac.signal.aborted) return;
        if (errorCode(e) === "UNAUTHORIZED") setView({ state: "guest" });
        else setView({ state: "error", message: errorMessage(e) });
      }
    })();
    return () => ac.abort();
  }, [reload]);

  const refresh = useCallback(() => setReload((n) => n + 1), []);

  const onAccessError = useCallback(
    (e: unknown) => {
      const code = errorCode(e);
      if (code === "NOT_FOUND") {
        setSelected(null);
        setNotice({ tone: "error", text: NO_ACCESS });
        headingRef.current?.focus();
        refresh();
        return true;
      }
      if (code === "UNAUTHORIZED") {
        setSelected(null);
        setNotice({ tone: "error", text: errorMessage(e) });
        refresh();
        return true;
      }
      return false;
    },
    [refresh],
  );

  function loggedIn(text: string) {
    setNotice({ tone: "info", text });
    refresh();
  }

  /** Patch the name in place: reloading the list would unmount the open store. */
  function renamed(publicId: string, name: string) {
    setView((v) =>
      v.state !== "ok"
        ? v
        : { ...v, stores: v.stores.map((s) => (s.store.public_id === publicId ? { ...s, store: { ...s.store, name } } : s)) },
    );
  }

  function transferred(name: string) {
    setSelected(null);
    setNotice({ tone: "info", text: `'${name}' 매장을 새 점주에게 넘겼어요.` });
    headingRef.current?.focus();
    refresh();
  }

  async function logout() {
    setLoggingOut(true);
    try {
      await api.logout();
      setSelected(null);
      loggedIn("로그아웃했어요.");
    } catch (e) {
      setNotice({ tone: "error", text: errorMessage(e) });
    } finally {
      setLoggingOut(false);
    }
  }

  const stores = view.state === "ok" ? view.stores : [];
  // With a single store there is nothing to pick, except right after losing access to one.
  const current =
    stores.find((s) => s.store.public_id === selected) ?? (stores.length === 1 && notice.text !== NO_ACCESS ? stores[0] : undefined);

  return (
    <div className="page admin">
      <h1 ref={headingRef} tabIndex={-1}>
        점주 관리
      </h1>
      <LiveStatus tone={notice.tone}>{notice.text}</LiveStatus>

      {view.state === "loading" && <p className="hint">불러오는 중…</p>}

      {view.state === "error" && (
        <div className="stack">
          <p className="error-text" role="alert">
            <span aria-hidden="true">⚠️ </span>
            {view.message}
          </p>
          <button type="button" className="btn btn-secondary" onClick={refresh}>
            다시 시도
          </button>
        </div>
      )}

      {view.state === "guest" && (
        <section className="card stack" aria-labelledby="admin-login-h">
          <h2 id="admin-login-h">로그인이 필요해요</h2>
          <p>매장을 관리하려면 점주로 등록된 카카오 계정으로 로그인해주세요.</p>
          <KakaoLoginButton next="/admin" onMockLoggedIn={() => loggedIn("로그인했어요.")} />
          <DevLoginPanel onLoggedIn={() => loggedIn("개발용 계정으로 로그인했어요.")} />
        </section>
      )}

      {view.state === "ok" && (
        <>
          <div className="user-bar">
            <p>
              <strong>{view.me.nickname ?? "손님"}</strong>님
            </p>
            <button type="button" className="btn btn-secondary btn-small" onClick={logout} disabled={loggingOut}>
              {loggingOut ? "로그아웃 중…" : "로그아웃"}
            </button>
          </div>

          {stores.length === 0 && (
            <section className="card stack" aria-labelledby="no-store-h">
              <h2 id="no-store-h">관리할 매장이 없어요</h2>
              <p>새 매장은 운영자에게, 기존 매장을 넘겨받을 때는 지금 점주에게 아래 내 ID를 보내주세요. 등록된 뒤 다시 확인하면 매장이 보여요.</p>
              <p>
                내 ID <code className="secret">{view.me.id}</code>
              </p>
              <CopyButton value={view.me.id} label="내 ID 복사" />
              <button type="button" className="btn btn-secondary" onClick={refresh}>
                등록 다시 확인
              </button>
            </section>
          )}

          {stores.length > 0 && (
            <details className="my-id">
              <summary>내 ID 보기</summary>
              <p className="hint">다른 점주에게서 매장을 넘겨받을 때 알려주는 값이에요.</p>
              <code className="secret">{view.me.id}</code>
              <CopyButton value={view.me.id} label="내 ID 복사" />
            </details>
          )}

          {stores.length > 0 && !current && (
            <section aria-labelledby="pick-h">
              <h2 id="pick-h">매장 선택</h2>
              <ul className="list">
                {stores.map((s) => (
                  <li key={s.store.public_id}>
                    <button
                      type="button"
                      className="btn btn-secondary"
                      onClick={() => {
                        setNotice({ tone: "info", text: "" });
                        setSelected(s.store.public_id);
                      }}
                    >
                      {s.store.name}
                      {s.role === "staff" && <span className="badge">직원</span>}
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {current && (
            <section aria-labelledby="store-h">
              <h2 id="store-h">{current.store.name}</h2>
              {stores.length > 1 && (
                <div className="stack">
                  <label htmlFor="store-picker">다른 매장 선택</label>
                  <select
                    id="store-picker"
                    value={current.store.public_id}
                    onChange={(e) => {
                      setNotice({ tone: "info", text: "" });
                      setSelected(e.target.value);
                    }}
                  >
                    {stores.map((s) => (
                      <option key={s.store.public_id} value={s.store.public_id}>
                        {s.store.name}
                      </option>
                    ))}
                  </select>
                </div>
              )}
              <StoreAdmin
                key={current.store.public_id}
                publicId={current.store.public_id}
                storeName={current.store.name}
                onAccessError={onAccessError}
                onRenamed={(name) => renamed(current.store.public_id, name)}
                onTransferred={() => transferred(current.store.name)}
              />
              {IS_MOCK && (
                <button
                  type="button"
                  className="btn btn-secondary mock-tools"
                  onClick={() => mockRevokeMembership(current.store.public_id)}
                >
                  (모의) 이 매장 권한 해제 — 다음 요청부터 404
                </button>
              )}
            </section>
          )}
        </>
      )}
    </div>
  );
}
