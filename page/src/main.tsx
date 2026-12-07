import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { devLoginAvailable } from "./api";
import { App } from "./App";
import "./styles.css";

// Ask once at startup whether the dev-only login is available (404 -> hidden).
void devLoginAvailable();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
