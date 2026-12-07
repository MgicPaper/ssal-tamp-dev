import { useEffect, useState } from "react";
import QRCode from "qrcode";

interface Props {
  value: string;
  label: string;
}

/** Renders `value` as a QR image (data URL, no network). */
export function QrCode({ value, label }: Props) {
  const [src, setSrc] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let alive = true;
    QRCode.toDataURL(value, { errorCorrectionLevel: "M", margin: 2, width: 640 })
      .then((url) => {
        if (alive) {
          setSrc(url);
          setFailed(false);
        }
      })
      .catch(() => {
        if (alive) setFailed(true);
      });
    return () => {
      alive = false;
    };
  }, [value]);

  if (failed) return <p role="alert">QR 이미지를 만들지 못했어요.</p>;
  if (!src) return <div className="qr qr-placeholder" aria-busy="true" />;
  return <img className="qr" src={src} alt={label} width={320} height={320} />;
}
