import { Link } from "react-router";

export function NotFoundPage() {
  return (
    <div className="page">
      <h1>페이지를 찾을 수 없어요</h1>
      <Link className="btn btn-secondary" to="/">
        홈으로
      </Link>
    </div>
  );
}
