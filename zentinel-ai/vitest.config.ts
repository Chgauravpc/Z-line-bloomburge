import { defineConfig } from "vitest/config";
import tsconfigPaths from "vite-tsconfig-paths";

// Deliberately separate from vite.config.ts, which wraps @lovable.dev/vite-tanstack-config
// and TanStack Start's own plugins -- neither is needed to run plain unit tests, and pulling
// them in would couple "can I run a unit test" to "does the full app build config resolve."
export default defineConfig({
  plugins: [tsconfigPaths()],
  test: {
    environment: "node",
    include: ["src/**/*.test.ts"],
  },
});
