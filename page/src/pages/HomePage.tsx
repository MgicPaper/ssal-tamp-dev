import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { api, isLoginErrorCode, type Coupon, type CouponStatus, type Me, type Promotion, type StampCard } from "../api";
import { DevLoginPanel } from "../components/DevLoginPanel";
import { KakaoLoginButton } from "../components/KakaoLoginButton";
import { WithdrawSection } from "../components/WithdrawSection";
import { LiveStatus } from "../components/LiveStatus";
import { StampGrid } from "../components/StampGrid";
import { ERROR_MESSAGES, errorCode, errorMessage, formatDate, isAbort } from "../lib/messages";

type Load<T> = { state: "loading" } | { state: "ok"; data: T } | { state: "error"; message: string };

type Session = { state: "loading" } | { state: "guest" } | { state: "user"; me: Me } | { state: "error"; message: string };

const COUPON_LABEL: Record<CouponStatus, string> = {
  active: "사용 가능",
  used: "사용 완료",
  expired: "기간 만료",
};

export function HomePage() {
  const [session, setSession] = useState<Session>({ state: "loading" });
  const [promos, setPromos] = useState<Load<Promotion[]>>({ state: "loading" });
  const [cards, setCards] = useState<Load<StampCard[]>>({ state: "loading" });
  const [coupons, setCoupons] = useState<Load<Coupon[]>>({ state: "loading" });
  const [reload, setReload] = useState(0);
  const [isMember, setIsMember] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const [notice, setNotice] = useState<{ tone: "info" | "error"; text: string }>({ tone: "info", text: "" });

  // `/?login_error=<CODE>` from a failed Kakao callback. Set after mount so the
  // already-mounted live region announces it. Only known codes map to a fixed
  // message; the raw query value is never rendered. The parameter is then
  // removed (history.replaceState via the router, keeping its location in sync).
  useEffect(() => {
    if (!searchParams.has("login_error")) return;
    const code = searchParams.get("login_error");
    if (isLoginErrorCode(code)) setNotice({ tone: "error", text: ERROR_MESSAGES[code] });
    const next = new URLSearchParams(searchParams);
    next.delete("login_error");
    const search = next.toString();
    navigate({ pathname: "/", search: search ? `?${search}` : "", hash: window.location.hash }, { replace: true });
  }, [searchParams, navigate]);

  useEffect(() => {
    const ac = new AbortController();
    api.promotions(ac.signal).then(
      (data) => setPromos({ state: "ok", data }),
      (e: unknown) => !isAbort(e) && setPromos({ state: "error", message: errorMessage(e) }),
    );
    return () => ac.abort();
  }, []);

  useEffect(() => {
    const ac = new AbortController();
    setSession({ state: "loading" });
    setIsMember(false);
    api.me(ac.signal).then(
      (me) => {
        setSession({ state: "user", me });
        setCards({ state: "loading" });
        setCoupons({ state: "loading" });
        // Optional link: any failure just leaves it hidden.
        api.adminStores(ac.signal).then(
          (stores) => setIsMember(stores.length > 0),
          () => {},
        );
        api.stampCards(ac.signal).then(
          (data) => setCards({ state: "ok", data }),
          (e: unknown) => !isAbort(e) && setCards({ state: "error", message: errorMessage(e) }),
        );
        api.coupons(ac.signal).then(
          (data) => setCoupons({ state: "ok", data }),
          (e: unknown) => !isAbort(e) && setCoupons({ state: "error", message: errorMessage(e) }),
        );
      },
      (e: unknown) => {
        if (isAbort(e)) return;
        if (errorCode(e) === "UNAUTHORIZED") setSession({ state: "guest" });
        else setSession({ state: "error", message: errorMessage(e) });
      },
    );
    return () => ac.abort();
  }, [reload]);

  const logout = useCallback(async () => {
    setLoggingOut(true);
    try {
      await api.logout();
      setNotice({ tone: "info", text: "로그아웃했어요." });
      setReload((n) => n + 1);
    } catch (e) {
      setNotice({ tone: "error", text: errorMessage(e) });
    } finally {
      setLoggingOut(false);
    }
  }, []);

  return (
    <div className="page home">
      <h1>쌀탐 스탬프</h1>
      <LiveStatus tone={notice.tone}>{notice.text}</LiveStatus>

      {session.state === "loading" && <p className="hint">불러오는 중…</p>}

      {session.state === "error" && (
        <div className="stack">
          <p className="error-text">
            <span aria-hidden="true">⚠️ </span>
            {session.message}
          </p>
          <button type="button" className="btn btn-secondary" onClick={() => setReload((n) => n + 1)}>
            다시 시도
          </button>
        </div>
      )}

      {session.state === "guest" && (
        <section className="card stack" aria-labelledby="login-h">
          <h2 id="login-h">내 스탬프 보기</h2>
          <p>매장에서 QR을 찍으면 자동으로 적립돼요. 로그인하면 모은 스탬프와 쿠폰을 볼 수 있어요.</p>
          <KakaoLoginButton
            next="/"
            onMockLoggedIn={() => {
              setNotice({ tone: "info", text: "로그인했어요." });
              setReload((n) => n + 1);
            }}
          />
          <DevLoginPanel
            onLoggedIn={() => {
              setNotice({ tone: "info", text: "개발용 계정으로 로그인했어요." });
              setReload((n) => n + 1);
            }}
          />
        </section>
      )}

      {session.state === "user" && (
        <>
          <div className="user-bar">
            <p>
              <strong>{session.me.nickname ?? "손님"}</strong>님, 반가워요
            </p>
            <div className="user-actions">
              {isMember && (
                <Link to="/admin" className="btn btn-secondary btn-small">
                  매장관리
                </Link>
              )}
              <button type="button" className="btn btn-secondary btn-small" onClick={logout} disabled={loggingOut}>
                {loggingOut ? "로그아웃 중…" : "로그아웃"}
              </button>
            </div>
          </div>

          <section aria-labelledby="cards-h">
            <h2 id="cards-h">내 스탬프 카드</h2>
            {cards.state === "loading" && <p className="hint">불러오는 중…</p>}
            {cards.state === "error" && <p className="error-text">⚠️ {cards.message}</p>}
            {cards.state === "ok" && cards.data.length === 0 && (
              <p className="hint">아직 모은 스탬프가 없어요. 매장에서 QR을 찍어보세요.</p>
            )}
            {cards.state === "ok" && (
              <ul className="list">
                {cards.data.map((c) => (
                  <li key={c.store.public_id} className="card">
                    <h3>{c.store.name}</h3>
                    <p className="count-line">
                      <strong>
                        {c.count} / {c.goal}
                      </strong>{" "}
                      · 보상: {c.reward_text}
                    </p>
                    <StampGrid count={c.count} goal={c.goal} />
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section aria-labelledby="coupons-h">
            <h2 id="coupons-h">쿠폰함</h2>
            {coupons.state === "loading" && <p className="hint">불러오는 중…</p>}
            {coupons.state === "error" && <p className="error-text">⚠️ {coupons.message}</p>}
            {coupons.state === "ok" && coupons.data.length === 0 && <p className="hint">보유한 쿠폰이 없어요.</p>}
            {coupons.state === "ok" && (
              <ul className="list">
                {coupons.data.map((c) => (
                  <li key={c.id} className={`card coupon coupon-${c.status}`}>
                    <h3>{c.store.name}</h3>
                    <p>
                      <span className={`badge badge-${c.status}`}>
                        <span aria-hidden="true">{c.status === "active" ? "🎁 " : c.status === "used" ? "✔ " : "⌛ "}</span>
                        {COUPON_LABEL[c.status]}
                      </span>{" "}
                      <span className="hint">발급 {formatDate(c.issued_at)}</span>
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <WithdrawSection
            onWithdrawn={() => {
              setNotice({
                tone: "info",
                text: "회원 탈퇴가 완료됐어요. 스탬프와 쿠폰이 모두 삭제됐어요. 그동안 이용해주셔서 감사해요.",
              });
              setReload((n) => n + 1);
            }}
            onSessionLost={() => setReload((n) => n + 1)}
          />
        </>
      )}

      <section aria-labelledby="promo-h">
        <h2 id="promo-h">행사 중인 매장</h2>
        {promos.state === "loading" && <p className="hint">불러오는 중…</p>}
        {promos.state === "error" && <p className="error-text">⚠️ {promos.message}</p>}
        {promos.state === "ok" && promos.data.length === 0 && <p className="hint">진행 중인 행사가 없어요.</p>}
        {promos.state === "ok" && (
          <ul className="list">
            {promos.data.map((p) => (
              <li key={p.store.public_id} className="card">
                <h3>{p.store.name}</h3>
                <p>{p.promo_text}</p>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
