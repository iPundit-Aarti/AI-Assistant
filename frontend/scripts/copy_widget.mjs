// Copies the widget build into the backend, which serves it at /widget/lumen.js
// (task 7.1). copy_web_assets.mjs (the web app) leaves this folder alone.
import { cp, rm } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const scriptDir = dirname(fileURLToPath(import.meta.url));
const source = resolve(scriptDir, "../widget/dist");
const target = resolve(scriptDir, "../../backend/lumen/web/widget");

await rm(target, { recursive: true, force: true });
await cp(source, target, { recursive: true });
