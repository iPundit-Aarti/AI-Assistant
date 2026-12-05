import { cp, mkdir, readdir, rm } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const scriptDir = dirname(fileURLToPath(import.meta.url));
const source = resolve(scriptDir, "../app/dist");
const target = resolve(scriptDir, "../../backend/lumen/web");
// The widget's build (copy_widget.mjs) lives here too; the two builds may run in any order.
const KEEP = new Set(["widget"]);

await mkdir(target, { recursive: true });
for (const entry of await readdir(target)) {
  if (!KEEP.has(entry)) {
    await rm(resolve(target, entry), { recursive: true, force: true });
  }
}
await cp(source, target, { recursive: true });
