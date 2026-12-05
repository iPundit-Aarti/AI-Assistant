import { defineConfig } from "vitest/config";

// Unit tests run in a browser-like page (the widget reads fetch and the page's address).
export default defineConfig({
  test: { environment: "jsdom" },
});
