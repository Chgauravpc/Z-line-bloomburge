import { defineConfig } from "@lovable.dev/vite-tanstack-config";

const ZLCG_BACKEND = process.env.ZLCG_BACKEND_URL ?? "http://localhost:8000";

/**
 * Two build targets, because the terminal has two homes.
 *
 * `npm run build` (the default) emits a plain client bundle plus a prerendered shell into
 * `dist/client`, which `uvicorn server.main:app` serves itself -- one process, one origin,
 * so the session cookie and the `/ws` upgrade work without CORS or a second server in
 * front. This is the supported target; see RUNBOOK section 9.
 *
 * `npm run build:cloudflare` is the Nitro/SSR worker the Lovable-hosted preview expects.
 * It is deliberately *not* the default: every call the frontend makes is path-relative, so
 * a worker deployed on its own has no backend at all -- the pages render and every request
 * 404s against the CDN. Leaving that on `build` meant the obvious command produced the
 * broken artifact.
 *
 * Read off `--mode` rather than an env var so one npm script works on both cmd.exe and a
 * POSIX shell -- `VAR=1 vite build` is a syntax error in the former.
 */
const modeFlag = process.argv.indexOf("--mode");
const CLOUDFLARE = modeFlag !== -1 && process.argv[modeFlag + 1] === "cloudflare";

export default defineConfig({
  nitro: CLOUDFLARE ? undefined : false,
  tanstackStart: {
    server: { entry: "server" },
    ...(CLOUDFLARE ? {} : { spa: { enabled: true } }),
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
