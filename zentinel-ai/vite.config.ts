import { defineConfig } from "@lovable.dev/vite-tanstack-config";

const ZLCG_BACKEND = process.env.ZLCG_BACKEND_URL ?? "http://localhost:8000";

export default defineConfig({
  tanstackStart: {
    server: { entry: "server" },
  },
  vite: {
    server: {
      proxy: {
        "/api": { target: ZLCG_BACKEND, changeOrigin: true },
        "/ws": { target: ZLCG_BACKEND, ws: true, changeOrigin: true },
        "/vendor": { target: ZLCG_BACKEND, changeOrigin: true },
      },
    },
  },
});
