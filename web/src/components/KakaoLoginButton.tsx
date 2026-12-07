import { startKakaoLogin } from "../api";

interface Props {
  next: string;
  /** Called in mock mode after the in-memory login (real mode navigates away). */
  onMockLoggedIn?: () => void;
}

export function KakaoLoginButton({ next, onMockLoggedIn }: Props) {
  return (
    <button
      type="button"
      className="btn btn-kakao"
      onClick={() => {
        if (startKakaoLogin(next) === "logged-in") onMockLoggedIn?.();
      }}
    >
      <span aria-hidden="true">💬</span> 카카오로 1초 로그인
    </button>
  );
}
