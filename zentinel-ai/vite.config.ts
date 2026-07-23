import { defineConfig } from "@lovable.dev/vite-tanstack-config";

const ZLCG_BACKEND = process.env.ZLCG_BACKEND_URL ?? "http://localhost:8000";

/**
 * Two build targets, because the terminal has two homes.
 *
 * Default (`npm run build`) is unchanged: SSR through Nitro, which is what the hosted
 * deploy expects.
 *
 * `npm run build:static` drops the SSR server and emits a plain client bundle plus a
 * prerendered shell, which `uvicorn server.main:app` serves itself. That is the
 * self-hosted path: one process, one origin, so the session cookie and the `/ws` upgrade
 * both work without CORS or a second server in front.
 *
 * Read off `--mode` rather than an env var so one npm script works on both cmd.exe and a
 * POSIX shell -- `VAR=1 vite build` is a syntax error in the former.
 */
const modeFlag = process.argv.indexOf("--mode");
const STATIC = modeFlag !== -1 && process.argv[modeFlag + 1] === "static";

export default defineConfig({
  nitro: STATIC ? false : undefined,
  tanstackStart: {
    server: { entry: "server" },
    ...(STATIC ? { spa: { enabled: true } } : {}),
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
