/*
 * Lumen's API client (task 2.4): openapi-fetch typed by the generated `paths`
 * (`pnpm gen:api`), with three small additions:
 * - the session's CSRF token in `X-CSRF-Token` on every change (DESIGN §19.1);
 * - `call(...)` turns an error answer into an `ApiError` and shows its message as a
 *   toast (except where the page shows it itself, like the sign-in form);
 * - a 401 means the session ended: the app's handler sends the person to sign in.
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
  onRequest({ request }) {
    if (!SAFE_METHODS.has(request.method) && csrfToken) {
      request.headers.set("X-CSRF-Token", csrfToken);
    }
    return request;
  },
  onResponse({ request, response }) {
    answeredPath.set(response, new URL(request.url).pathname);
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
