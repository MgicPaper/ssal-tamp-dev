import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// SPA and API share one origin in production (`/` -> SPA, `/api` -> FastAPI).
// In development the Vite dev server proxies `/api` to the local backend so
// cookies stay same-origin and no CORS configuration is needed.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": {
        target: "http://localhost:8000",
        changeOrigin: false,
      },
    },
  },
  build: {
    sourcemap: false,
  },
});
