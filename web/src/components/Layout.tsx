import { Link, Outlet } from "react-router";
import { IS_MOCK } from "../api";

export function Layout() {
  return (
    <>
      {IS_MOCK && (
        <p className="mock-banner" role="note">
          모의(MOCK) 모드 — 실제 서버 없이 가짜 데이터로 동작해요
        </p>
      )}
      <header className="site-header">
        <Link to="/" className="brand">
          쌀탐 스탬프
        </Link>
      </header>
      <main className="container">
        <Outlet />
      </main>
    </>
  );
}
