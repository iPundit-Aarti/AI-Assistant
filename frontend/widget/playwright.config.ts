import { defineConfig, devices } from "@playwright/test";

// Task 7.1 Check, run with `pnpm test:ui` from frontend/widget after `pnpm build` (not
// part of `pnpm test`: it needs browsers). The example host page
// (examples/host-page/index.html) with the built widget; Lumen's API is answered by the
// tests themselves, so no backend is needed.
// Chrome, Firefox and Safari's engine (WebKit); Edge too on Windows, where it is
// installed. Firefox and WebKit need `pnpm exec playwright install firefox webkit` once.
const PORT = 5198;

export default defineConfig({
  testDir: "e2e",
  testMatch: "**/*.e2e.ts",
  outputDir: "test-results",
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    viewport: { width: 1280, height: 900 },
  },
  projects: [
    { name: "chrome", use: { ...devices["Desktop Chrome"] } },
    { name: "firefox", use: { ...devices["Desktop Firefox"] } },
    { name: "safari", use: { ...devices["Desktop Safari"] } },
    ...(process.platform === "win32"
      ? [
          {
            name: "edge",
            use: { ...devices["Desktop Edge"], channel: "msedge" },
          },
        ]
      : []),
  ],
  webServer: {
    command: "node scripts/serve-host-page.mjs",
    url: `http://127.0.0.1:${PORT}/widget/lumen.js`,
    reuseExistingServer: false,
    timeout: 60_000,
    // Lumen's API is never reached: the tests answer /api themselves.
    env: { PORT: String(PORT), LUMEN_API_URL: "http://127.0.0.1:9" },
  },
});
