// Types of Lumen's API, generated from the backend (`pnpm gen:api`). The request helper
// with the CSRF header and error toasts comes with the app shell (task 2.4).
export type { components, operations, paths } from "./schema";

/** A response body type by schema name, for example `Schema<"DocumentOut">`. */
export type Schema<
  Name extends keyof import("./schema").components["schemas"],
> = import("./schema").components["schemas"][Name];
export {
  ApiError,
  api,
  apiUrl,
  authHeaders,
  call,
  getBearerToken,
  getCsrfToken,
  onUnauthorized,
  setApiBase,
  setBearerToken,
  setCsrfToken,
} from "./client";
export {
  type LiveConnection,
  type LiveEvent,
  type LiveMessage,
  liveUrl,
  openLive,
} from "./live";
