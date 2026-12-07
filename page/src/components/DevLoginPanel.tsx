import { useId, useState, type FormEvent } from "react";
import { api } from "../api";
import { errorMessage } from "../lib/messages";
import { useDevLoginAvailable } from "../lib/useDevLogin";

const PRESETS = [
  { kakaoId: "dev-tester-a", nickname: "테스트 손님 A" },
  { kakaoId: "dev-tester-b", nickname: "테스트 손님 B" },
  { kakaoId: "dev-tester-c", nickname: "테스트 손님 C" },
] as const;

/** Stable kakao_id for a typed nickname (FNV-1a), so the same name is the same test user. */
function kakaoIdFor(nickname: string): string {
  let h = 0x811c9dc5;
  for (const ch of nickname) {
    h ^= ch.codePointAt(0)!;
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return `dev-name-${h.toString(16).padStart(8, "0")}`;
}

interface Props {
  /** Called after the dev session cookie is set; the caller re-checks /api/auth/me. */
  onLoggedIn: () => void;
}

/**
 * Dev-only login for phone/LAN testing. Renders nothing unless the server's
 * `GET /api/auth/dev/status` returned 200 {"dev_login": true} at startup.
 */
export function DevLoginPanel({ onLoggedIn }: Props) {
  const available = useDevLoginAvailable();
  const [nickname, setNickname] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const inputId = useId();
  const noteId = useId();

  if (!available) return null;

  async function login(kakaoId: string, nick: string) {
    setBusy(true);
    setError("");
    try {
      await api.devLogin(kakaoId, nick);
      onLoggedIn();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    const nick = nickname.trim();
    if (!nick) {
      setError("닉네임을 입력해주세요.");
      return;
    }
    void login(kakaoIdFor(nick), nick);
  }

  return (
    <fieldset className="dev-login" aria-describedby={noteId} disabled={busy}>
      <legend>
        <span aria-hidden="true">🛠 </span>개발용 로그인
      </legend>
      <p id={noteId} className="hint">
        테스트 서버 전용이에요. 카카오 없이 테스트 계정으로 로그인해요. 실제 서비스에는 나타나지 않아요.
      </p>
      <div className="dev-presets">
        {PRESETS.map((p) => (
          <button
            key={p.kakaoId}
            type="button"
            className="btn btn-secondary btn-small"
            onClick={() => void login(p.kakaoId, p.nickname)}
          >
            {p.nickname}
          </button>
        ))}
      </div>
      <form className="stack" onSubmit={submit}>
        <label htmlFor={inputId}>다른 닉네임으로 로그인</label>
        <input
          id={inputId}
          value={nickname}
          maxLength={100}
          autoComplete="off"
          onChange={(e) => setNickname(e.target.value)}
          placeholder="예: 홍길동"
        />
        <button type="submit" className="btn btn-secondary">
          {busy ? "로그인 중…" : "개발용 로그인"}
        </button>
      </form>
      {error && (
        <p className="error-text" role="alert">
          <span aria-hidden="true">⚠️ </span>
          {error}
        </p>
      )}
    </fieldset>
  );
}
