import { defineConfig } from "@playwright/test";

// Browser checks of the component gallery (task 2.3): axe and screenshots.
// Run with `pnpm test:ui` from frontend/app. Not part of `pnpm test` (needs a browser).
export default defineConfig({
  testDir: "e2e",
  testMatch: "**/*.e2e.ts",
  outputDir: "test-results",
  use: {
    baseURL: "http://127.0.0.1:5199",
    viewport: { width: 1280, height: 900 },
  },
  webServer: {
    command: "pnpm exec vite --port 5199 --strictPort --host 127.0.0.1",
    url: "http://127.0.0.1:5199/dev/ui",
    reuseExistingServer: true,
    timeout: 120_000,
  },
});
