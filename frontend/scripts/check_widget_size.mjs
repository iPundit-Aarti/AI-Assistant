// Fails the widget build when dist/lumen.js is over its gzipped size limit (task 7.1,
// DESIGN §16.3). The limit is `lumen.maxGzipKB` in frontend/widget/package.json.
import { readFile } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { gzipSync } from "node:zlib";

const widget = resolve(dirname(fileURLToPath(import.meta.url)), "../widget");
const manifest = JSON.parse(
  await readFile(resolve(widget, "package.json"), "utf8"),
);
const limit = Number(manifest.lumen?.maxGzipKB);
if (!Number.isFinite(limit) || limit <= 0) {
  console.error(
    'Set "lumen": { "maxGzipKB": <number> } in widget/package.json.',
  );
  process.exit(1);
}

const script = await readFile(resolve(widget, "dist/lumen.js"));
const size = gzipSync(script, { level: 9 }).length / 1024;
const line = `Widget: lumen.js is ${size.toFixed(1)} KB gzipped (limit ${limit} KB).`;
if (size > limit) {
  console.error(
    `${line} Too big: make it smaller or load the extra part later.`,
  );
  process.exit(1);
}
console.log(line);
