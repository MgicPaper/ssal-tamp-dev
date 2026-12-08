import { useState } from "react";

/** `navigator.clipboard` needs https/localhost; fall back for http LAN testing. */
async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const el = document.createElement("textarea");
    el.value = text;
    el.setAttribute("readonly", "");
    el.style.position = "fixed";
    el.style.opacity = "0";
    document.body.appendChild(el);
    const previous = document.activeElement;
    el.select();
    let ok = false;
    try {
      ok = document.execCommand("copy");
    } catch {
      ok = false;
    }
    el.remove();
    if (previous instanceof HTMLElement) previous.focus();
    return ok;
  }
}

export function CopyButton({ value, label }: { value: string; label: string }) {
  const [result, setResult] = useState("");
  return (
    <div>
      <button
        type="button"
        className="btn btn-secondary"
        onClick={async () => {
          setResult("");
          setResult((await copyText(value)) ? "복사했어요." : "복사하지 못했어요. 위 글자를 직접 선택해 복사해주세요.");
        }}
      >
        <span aria-hidden="true">📋 </span>
        {label}
      </button>
      <p className="hint copy-result" role="status" aria-live="polite">
        {result}
      </p>
    </div>
  );
}
