// Serves the example host page (examples/host-page/index.html) with the built widget at
// /widget/lumen.js, and passes /api to Lumen (LUMEN_API_URL, default
// http://127.0.0.1:8600) so the page and Lumen share one address and the sign-in cookie
// works, as when Lumen serves the widget itself (task 7.1). Live updates
// (`/api/live`, a WebSocket) pass through too, with the page's own Host header, so Lumen
// sees the same site as the page (task 10.3). Run `pnpm build` first.
//   pnpm host-page            → http://127.0.0.1:5180
import { readFile } from "node:fs/promises";
import http from "node:http";
import net from "node:net";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const port = Number(process.env.PORT ?? 5180);
const api = new URL(process.env.LUMEN_API_URL ?? "http://127.0.0.1:8600");
const FILES = {
  "/": [resolve(here, "../../../examples/host-page/index.html"), "text/html"],
  "/widget/lumen.js": [resolve(here, "../dist/lumen.js"), "text/javascript"],
};

function proxy(request, response) {
  const forwarded = http.request(
    {
      host: api.hostname,
      port: api.port,
      path: request.url,
      method: request.method,
      headers: { ...request.headers, host: api.host },
    },
    (answer) => {
      response.writeHead(answer.statusCode ?? 502, answer.headers);
      answer.pipe(response);
    },
  );
  forwarded.on("error", () => {
    response.writeHead(502, { "Content-Type": "application/json" });
    response.end(
      JSON.stringify({ code: "unreachable", message: "Lumen isn't running." }),
    );
  });
  request.pipe(forwarded);
}

const server = http.createServer(async (request, response) => {
  const path = new URL(request.url ?? "/", "http://localhost").pathname;
  if (
    path.startsWith("/api/") ||
    path === "/login" ||
    path.startsWith("/assets/")
  ) {
    proxy(request, response);
    return;
  }
  const file = FILES[path];
  if (!file) {
    response.writeHead(404).end("Not found");
    return;
  }
  try {
    const body = await readFile(file[0]);
    response.writeHead(200, {
      "Content-Type": `${file[1]}; charset=utf-8`,
      "Cache-Control": "no-cache",
    });
    response.end(body);
  } catch {
    response.writeHead(404).end(`Missing ${file[0]}: run pnpm build first.`);
  }
});

// Live updates: pass the WebSocket through to Lumen unchanged.
server.on("upgrade", (request, socket, head) => {
  const path = new URL(request.url ?? "/", "http://localhost").pathname;
  if (path !== "/api/live") {
    socket.destroy();
    return;
  }
  const upstream = net.connect(Number(api.port || 80), api.hostname, () => {
    const lines = [
      `${request.method} ${request.url} HTTP/${request.httpVersion}`,
    ];
    for (let i = 0; i < request.rawHeaders.length; i += 2) {
      lines.push(`${request.rawHeaders[i]}: ${request.rawHeaders[i + 1]}`);
    }
    upstream.write(`${lines.join("\r\n")}\r\n\r\n`);
    if (head?.length) upstream.write(head);
    upstream.pipe(socket);
    socket.pipe(upstream);
  });
  upstream.on("error", () => socket.destroy());
  socket.on("error", () => upstream.destroy());
});

server.listen(port, "127.0.0.1", () => {
  console.log(
    `Example host page: http://127.0.0.1:${port}/ (Lumen at ${api.origin})`,
  );
});
