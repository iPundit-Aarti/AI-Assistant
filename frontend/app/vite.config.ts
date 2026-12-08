import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// In development the API runs separately (`uv run lumen serve`); the dev server passes
// /api to it, so the app and the API share one address and the sign-in cookie works.
// LUMEN_API_URL points elsewhere (the browser tests use their own backend).
const api = process.env.LUMEN_API_URL ?? "http://127.0.0.1:8600";

// The build uses relative addresses (`./assets/...`): they follow the page's <base>, which
// Lumen's server sets from its public address, so one build works at a site's root and
// under a path such as the company portal's `/chatbot` (pilot, 2026-12-08).
export default defineConfig(({ command }) => ({
  base: command === "build" ? "./" : "/",
  plugins: [react(), tailwindcss()],
  server: { proxy: { "/api": { target: api, changeOrigin: false, ws: true } } },
}));
