import { useId } from "react";
import { REASON_MAX } from "../api";
import { reasonLength } from "../lib/reason";

interface Props {
  value: string;
  onChange: (value: string) => void;
}

/** Required reason for manual issuance, with a live character counter. */
export function ReasonField({ value, onChange }: Props) {
  const id = useId();
  const noteId = useId();
  const countId = useId();
  const length = reasonLength(value);
  const over = length > REASON_MAX;

  return (
    <div className="stack">
      <label htmlFor={id}>
        사유 <span className="hint">(필수)</span>
      </label>
      <textarea
        id={id}
        rows={3}
        required
        value={value}
        onChange={(e) => onChange(e.target.value)}
        aria-invalid={over}
        aria-describedby={`${noteId} ${countId}`}
        placeholder="예: 결제 단말 오류로 직접 발급"
      />
      <p id={countId} className={`counter ${over ? "error-text" : "hint"}`}>
        {length} / {REASON_MAX}자{over && " · 글자 수를 줄여주세요"}
      </p>
      <p id={noteId} className="record-note">
        <span aria-hidden="true">📝 </span>수동 발급은 사유와 함께 발급 기록에 남아요.
      </p>
    </div>
  );
}
