import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The widget builds to one script, dist/lumen.js (task 7.1), that the backend serves at
// /widget/lumen.js; its stylesheet is inside the script (placed in the shadow root).
// `pnpm dev` serves index.html with /api passed to Lumen, like the web app.
const api = process.env.LUMEN_API_URL ?? "http://127.0.0.1:8600";

export default defineConfig(({ command }) => ({
  plugins: [react(), tailwindcss()],
  // A library build leaves process.env alone; React needs it decided at build time.
  define:
    command === "build"
      ? { "process.env.NODE_ENV": JSON.stringify("production") }
      : {},
  server: { proxy: { "/api": { target: api, changeOrigin: false } } },
  build: {
    target: "es2022",
    lib: {
      entry: "src/main.tsx",
      name: "LumenWidget",
      formats: ["iife"],
      fileName: () => "lumen.js",
    },
  },
}));
