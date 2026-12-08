/*
 * Lumen's API client (task 2.4): openapi-fetch typed by the generated `paths`
 * (`pnpm gen:api`), with three small additions:
 * - the session's CSRF token in `X-CSRF-Token` on every change (DESIGN §19.1);
 * - `call(...)` turns an error answer into an `ApiError` and shows its message as a
 *   toast (except where the page shows it itself, like the sign-in form);
 * - a 401 means the session ended: the app's handler sends the person to sign in;
 * - for the widget (task 7.2): Lumen's own address and a bearer token (`setApiBase`,
 *   `setBearerToken`).
 */
import createClient, { type Middleware } from "openapi-fetch";

import { toast } from "../ui";
import type { paths } from "./schema";

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);
// Errors these pages show themselves (a 401 from /api/me just means "not signed in").
const QUIET_PATHS = new Set([
  "/api/auth/login",
  "/api/auth/options",
  "/api/me",
]);
const UNREACHABLE =
  "Lumen can't be reached. Check that it is running, then try again.";

/** An error answer from the API: `{code, message, details}` (AGENTS §3). */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly details: Record<string, unknown> = {},
  ) {
    super(message);
    this.name = "ApiError";
  }
}

let csrfToken: string | null = null;
let unauthorizedHandler: (() => void) | null = null;
// The widget (task 7.2) runs on another site: it calls Lumen's own address with its
// widget session as a bearer token instead of the cookie and CSRF token.
let apiBase: string | null = null;
// The path part of `apiBase` ("/chatbot" behind a portal's path, else ""): removed again
// when an answer's path is compared with QUIET_PATHS.
let apiBasePath = "";
let bearerToken: string | null = null;

/** Call Lumen at `url` (the widget's script address) instead of this page's address.
 *  The address may have a path (`https://portal.example.com/chatbot`). */
export function setApiBase(url: string | null): void {
  apiBase = url ? url.replace(/\/+$/, "") : url;
  apiBasePath = apiBase ? new URL(apiBase).pathname.replace(/\/+$/, "") : "";
}

/** The full address of an API path, for requests made outside `api`. */
export function apiUrl(path: string): string {
  return (apiBase ?? globalThis.location?.origin ?? "") + path;
}

/** Use a widget session (`Authorization: Bearer …`); null goes back to the cookie. */
export function setBearerToken(token: string | null): void {
  bearerToken = token;
}

/** The widget session's token, for live updates (sent as their first request). */
export function getBearerToken(): string | null {
  return bearerToken;
}

/** The sign-in headers for requests made outside `api`: the bearer token, or else the
 *  CSRF token. */
export function authHeaders(): Record<string, string> {
  if (bearerToken) return { Authorization: `Bearer ${bearerToken}` };
  return csrfToken ? { "X-CSRF-Token": csrfToken } : {};
}

/** Remember the session's CSRF token (from sign-in or `GET /api/me`). */
export function setCsrfToken(token: string | null): void {
  csrfToken = token;
}

/** The session's CSRF token, for requests made outside `api` (uploads with progress). */
export function getCsrfToken(): string | null {
  return csrfToken;
}

/** What to do when a request finds the session has ended (send them to sign in). */
export function onUnauthorized(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

// The path each answer came from (an answer's own URL can be empty).
const answeredPath = new WeakMap<Response, string>();

const csrf: Middleware = {
  async onRequest({ request }) {
    let sent = request;
    if (apiBase) {
      // Read the body first: `new Request(url, request)` would send it as a stream,
      // which Chromium allows only over HTTP/2 (ERR_ALPN_NEGOTIATION_FAILED over
      // HTTP/1.1, as behind many proxies).
      const url = new URL(request.url);
      const body = SAFE_METHODS.has(request.method)
        ? null
        : await request.arrayBuffer();
      sent = new Request(apiBase + url.pathname + url.search, {
        method: request.method,
        headers: request.headers,
        body: body && body.byteLength > 0 ? body : null,
        credentials: request.credentials,
        signal: request.signal,
      });
    }
    if (bearerToken) {
      sent.headers.set("Authorization", `Bearer ${bearerToken}`);
    } else if (!SAFE_METHODS.has(sent.method) && csrfToken) {
      sent.headers.set("X-CSRF-Token", csrfToken);
    }
    return sent;
  },
  onResponse({ request, response }) {
    let path = new URL(request.url).pathname;
    if (apiBasePath && path.startsWith(`${apiBasePath}/`))
      path = path.slice(apiBasePath.length);
    answeredPath.set(response, path);
    return response;
  },
};

/** The typed client: `api.GET("/api/admin/sources")`, `api.POST(...)`, … */
export const api = createClient<paths>({
  baseUrl: globalThis.location?.origin ?? "",
  credentials: "same-origin",
  fetch: (request) => globalThis.fetch(request), // looked up per call (tests replace it)
});
api.use(csrf);

interface Result<T> {
  data?: T;
  error?: unknown;
  response: Response;
}

/** The data of a call, or an `ApiError` (shown as a toast unless the page shows it). */
export async function call<T>(request: Promise<Result<T>>): Promise<T> {
  let result: Result<T>;
  try {
    result = await request;
  } catch {
    toast.error(UNREACHABLE);
    throw new ApiError(0, "unreachable", UNREACHABLE);
  }
  const { response } = result;
  if (response.ok) return result.data as T;

  const body = (result.error ?? {}) as Partial<{
    code: string;
    message: string;
    details: Record<string, unknown>;
  }>;
  const error = new ApiError(
    response.status,
    body.code ?? "http_error",
    body.message ?? `The request failed (${response.status}).`,
    body.details ?? {},
  );
  const path = answeredPath.get(response) ?? "";
  if (QUIET_PATHS.has(path)) throw error;
  if (response.status === 401) {
    unauthorizedHandler?.();
    throw error;
  }
  toast.error(error.message);
  throw error;
}
