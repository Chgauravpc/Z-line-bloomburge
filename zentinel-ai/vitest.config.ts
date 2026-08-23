import { defineConfig } from "vitest/config";
import tsconfigPaths from "vite-tsconfig-paths";

// Deliberately separate from vite.config.ts, which wraps @lovable.dev/vite-tanstack-config
// and TanStack Start's own plugins -- neither is needed to run plain unit tests, and pulling
// them in would couple "can I run a unit test" to "does the full app build config resolve."
export default defineConfig({
  plugins: [tsconfigPaths()],
  test: {
    // Stays "node" for everything. The one suite that needs a DOM declares
    // `// @vitest-environment jsdom` in its own docblock, so component tests do not put every
    // other file on a different runtime.
    environment: "node",
    include: ["src/**/*.test.{ts,tsx}"],
  },
});
