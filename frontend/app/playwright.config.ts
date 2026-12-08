import { existsSync } from "node:fs";

import { defineConfig } from "@playwright/test";

// Browser checks, run with `pnpm test:ui` from frontend/app (not part of `pnpm test`:
// they need a browser).
// - Component gallery (task 2.3): axe and screenshots.
// - App shell (task 2.4): sign-in and the portal against a real backend on a throwaway
//   database. Needs LUMEN_TEST_DATABASE_URL (a Postgres superuser login, as for the
//   backend's integration tests); without it those tests are skipped.
// - Agent console (task 10.3): the widget on the example host page (port 5197, passing
//   /api to the same backend) and the console in a second browser. Needs the built
//   widget (`pnpm -r build`); without it that test is skipped.
const API_PORT = 8699;
const HOST_PAGE_PORT = 5197;
const withBackend = Boolean(process.env.LUMEN_TEST_DATABASE_URL);
const withWidget = existsSync("../widget/dist/lumen.js");

export default defineConfig({
  testDir: "e2e",
  testMatch: "**/*.e2e.ts",
  outputDir: "test-results",
  workers: 1, // the sign-in tests share one backend and its login limits
  use: {
    baseURL: "http://127.0.0.1:5199",
    viewport: { width: 1280, height: 900 },
  },
  webServer: [
    ...(withBackend
      ? [
          {
            command: "uv run --project ../../backend python e2e/backend.py",
            url: `http://127.0.0.1:${API_PORT}/healthz`,
            reuseExistingServer: false,
            timeout: 180_000,
            env: { LUMEN_E2E_PORT: String(API_PORT) },
          },
        ]
      : []),
    ...(withBackend && withWidget
      ? [
          {
            command: "node ../widget/scripts/serve-host-page.mjs",
            url: `http://127.0.0.1:${HOST_PAGE_PORT}/widget/lumen.js`,
            reuseExistingServer: false,
            timeout: 60_000,
            env: {
              PORT: String(HOST_PAGE_PORT),
              LUMEN_API_URL: `http://127.0.0.1:${API_PORT}`,
            },
          },
        ]
      : []),
    {
      command: "pnpm exec vite --port 5199 --strictPort --host 127.0.0.1",
      url: "http://127.0.0.1:5199/dev/ui",
      reuseExistingServer: false,
      timeout: 120_000,
      env: { LUMEN_API_URL: `http://127.0.0.1:${API_PORT}` },
    },
  ],
});
