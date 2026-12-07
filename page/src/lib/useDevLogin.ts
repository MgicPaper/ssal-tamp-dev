import { useEffect, useState } from "react";
import { devLoginAvailable } from "../api";

/** false until the startup `GET /api/auth/dev/status` says dev login is on. */
export function useDevLoginAvailable(): boolean {
  const [available, setAvailable] = useState(false);
  useEffect(() => {
    let alive = true;
    devLoginAvailable().then((v) => {
      if (alive) setAvailable(v);
    });
    return () => {
      alive = false;
    };
  }, []);
  return available;
}
