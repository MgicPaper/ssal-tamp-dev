import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { api, KEY_LABEL_MAX, type CreatedDeviceKey, type DeviceKey } from "../../api";
import { formatDate, isAbort } from "../../lib/messages";
import { formErrorMessage } from "../../lib/reason";
import { CopyButton } from "../CopyButton";
import { LiveStatus } from "../LiveStatus";
import type { PanelProps } from "./types";

export function KeysPanel({ publicId, onAccessError }: PanelProps) {
  const [keys, setKeys] = useState<DeviceKey[] | null>(null);
  const [loadError, setLoadError] = useState("");
  const [reload, setReload] = useState(0);
  const [label, setLabel] = useState("");
  // The plaintext key lives only here, until dismissed or the view unmounts.
  const [created, setCreated] = useState<CreatedDeviceKey | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ tone: "success" | "error"; text: string }>({ tone: "success", text: "" });
  const createdRef = useRef<HTMLHeadingElement>(null);
  const listRef = useRef<HTMLHeadingElement>(null);
  const triggers = useRef(new Map<string, HTMLButtonElement>());
  const restoreFocus = useRef<string | null>(null);

  // Counted as the server does: code points, after trimming.
  const labelLength = [...label.trim()].length;

  const refresh = useCallback(() => setReload((n) => n + 1), []);

  useEffect(() => {
    const ac = new AbortController();
    setLoadError("");
    api.adminKeys(publicId, ac.signal).then(
      (data) => setKeys(data),
      (e: unknown) => {
        if (isAbort(e) || onAccessError(e)) return;
        setLoadError(formErrorMessage(e));
      },
    );
    return () => ac.abort();
  }, [publicId, reload, onAccessError]);

  useEffect(() => {
    if (created) createdRef.current?.focus();
  }, [created]);

  useEffect(() => {
    if (confirming === null && restoreFocus.current !== null) {
      triggers.current.get(restoreFocus.current)?.focus();
      restoreFocus.current = null;
    }
  }, [confirming]);

  async function create(e: FormEvent) {
    e.preventDefault();
    const name = label.trim();
    if (!name || labelLength > KEY_LABEL_MAX) {
      const text = name ? `기기 이름은 ${KEY_LABEL_MAX}자 이내로 입력해주세요.` : "기기 이름을 입력해주세요.";
      setNotice({ tone: "error", text });
      return;
    }
    setBusy(true);
    setNotice({ tone: "success", text: "" });
    try {
      const res = await api.adminCreateKey(publicId, name);
      setCreated(res);
      setLabel("");
      setNotice({ tone: "success", text: `'${res.label}' 기기 키를 만들었어요. 지금 복사해두세요.` });
      refresh();
    } catch (err) {
      if (!onAccessError(err)) setNotice({ tone: "error", text: formErrorMessage(err) });
    } finally {
      setBusy(false);
    }
  }

  function cancelRevoke(id: string) {
    restoreFocus.current = id;
    setConfirming(null);
  }

  async function revoke(key: DeviceKey) {
    setBusy(true);
    setNotice({ tone: "success", text: "" });
    try {
      await api.adminRevokeKey(publicId, key.id);
      setConfirming(null);
      setNotice({ tone: "success", text: `'${key.label}' 기기 키를 폐기했어요.` });
      listRef.current?.focus();
      refresh();
    } catch (err) {
      if (!onAccessError(err)) setNotice({ tone: "error", text: formErrorMessage(err) });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <form className="stack" onSubmit={create} noValidate>
        <label htmlFor="key-label">새 기기 이름</label>
        <input
          id="key-label"
          value={label}
          maxLength={KEY_LABEL_MAX}
          aria-invalid={labelLength > KEY_LABEL_MAX}
          aria-describedby="key-label-count"
          autoComplete="off"
          onChange={(e) => setLabel(e.target.value)}
          placeholder="예: 카운터 태블릿"
        />
        <p id="key-label-count" className="counter hint">
          {labelLength} / {KEY_LABEL_MAX}자
        </p>
        <button type="submit" className="btn btn-primary" disabled={busy}>
          기기 키 만들기
        </button>
      </form>

      <LiveStatus tone={notice.tone}>{notice.text}</LiveStatus>

      {created && (
        <section className="card key-once stack" aria-labelledby="key-once-h">
          <h3 id="key-once-h" ref={createdRef} tabIndex={-1}>
            '{created.label}' 기기 키
          </h3>
          <p className="error-text">
            <span aria-hidden="true">⚠️ </span>이 키는 지금 한 번만 보여요. 닫거나 화면을 벗어나면 다시 볼 수 없어요.
          </p>
          <code className="secret">{created.key}</code>
          <CopyButton value={created.key} label="키 복사" />
          <button type="button" className="btn btn-secondary" onClick={() => setCreated(null)}>
            안전한 곳에 저장했어요, 닫기
          </button>
        </section>
      )}

      <h3 className="section-h" ref={listRef} tabIndex={-1}>
        기기 키 목록
      </h3>
      {loadError && (
        <div role="alert">
          <p className="error-text">
            <span aria-hidden="true">⚠️ </span>
            {loadError}
          </p>
          <button type="button" className="btn btn-secondary" onClick={refresh}>
            다시 시도
          </button>
        </div>
      )}
      {!loadError && keys === null && <p className="hint">불러오는 중…</p>}
      {keys?.length === 0 && <p className="hint">등록된 기기 키가 없어요.</p>}
      <ul className="list">
        {keys?.map((k) => (
          <li key={k.id} className="card">
            <p className="key-head">
              <strong>{k.label}</strong>
              {k.revoked_at && <span className="badge badge-expired">폐기됨</span>}
            </p>
            <dl className="meta">
              <dt>만든 시각</dt>
              <dd>{formatDate(k.created_at)}</dd>
              <dt>마지막 사용</dt>
              <dd>{k.last_used_at ? formatDate(k.last_used_at) : "사용 안 함"}</dd>
              {k.revoked_at && (
                <>
                  <dt>폐기 시각</dt>
                  <dd>{formatDate(k.revoked_at)}</dd>
                </>
              )}
            </dl>
            {!k.revoked_at && confirming !== k.id && (
              <button
                type="button"
                className="btn btn-secondary btn-small"
                ref={(el) => {
                  if (el) triggers.current.set(k.id, el);
                  else triggers.current.delete(k.id);
                }}
                onClick={() => setConfirming(k.id)}
                aria-label={`${k.label} 키 폐기`}
              >
                폐기
              </button>
            )}
            {!k.revoked_at && confirming === k.id && (
              <div
                className="stack"
                role="group"
                aria-label={`${k.label} 키 폐기 확인`}
                onKeyDown={(e) => {
                  if (e.key === "Escape" && !busy) cancelRevoke(k.id);
                }}
              >
                <p className="error-text">폐기하면 이 키를 쓰는 기기는 더 이상 QR을 발급할 수 없어요. 되돌릴 수 없어요.</p>
                <button type="button" className="btn btn-danger" onClick={() => void revoke(k)} disabled={busy}>
                  {busy ? "폐기 중…" : "폐기 확인"}
                </button>
                <button type="button" className="btn btn-secondary" autoFocus onClick={() => cancelRevoke(k.id)} disabled={busy}>
                  취소
                </button>
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
