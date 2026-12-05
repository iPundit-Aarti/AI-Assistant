/*
 * Signing the widget in (task 7.2, DESIGN §16.2).
 *
 * With a `widget-id`: the widget asks the host app's own endpoint (`token-url`, with the
 * host's cookies) for a short-lived signed token, and sends it to Lumen
 * (`POST /api/widget/session`, never with cookies). Lumen answers with a 30-minute session
 * token, which every later call sends as `Authorization: Bearer …` (decided by the
 * developer, 2026-12-05); the widget signs in again two minutes before it ends. Without
 * `token-url` the widget asks for an anonymous visitor's session (if the widget allows
 * it); renewing sends the current session so the visitor keeps their conversations.
 *
 * Without a `widget-id` (development, or Lumen's own pages) it uses the Lumen sign-in of
 * the same site, as in task 7.1.
 */
import {
  ApiError,
  api,
  apiUrl,
  setBearerToken,
  setCsrfToken,
} from "@lumen/shared";
import { useCallback, useEffect, useRef, useState } from "react";

export type SessionStatus =
  | "loading"
  | "ready"
  | "signed-out" // no Lumen sign-in on this site (no widget-id)
  | "host-signed-out" // the host app has no signed-in person
  | "refused" // Lumen refused the widget's sign-in
  | "unreachable";

export interface SignInResult {
  status: SessionStatus;
  token?: string;
  expiresIn?: number; // seconds
  message?: string;
}

interface WidgetSession {
  token: string;
  expires_in: number;
}

const RENEW_BEFORE_SECONDS = 120;
const MIN_RENEW_MS = 30_000;

/** When to sign in again for a session lasting `expiresIn` seconds (ms from now). */
export function renewIn(expiresIn: number): number {
  return Math.max(MIN_RENEW_MS, (expiresIn - RENEW_BEFORE_SECONDS) * 1000);
}

async function hostToken(tokenUrl: string): Promise<SignInResult | string> {
  let response: Response;
  try {
    response = await fetch(tokenUrl, {
      credentials: "include",
      headers: { Accept: "application/json" },
    });
  } catch {
    return { status: "unreachable" };
  }
  if (response.status === 401 || response.status === 403)
    return { status: "host-signed-out" };
  const body = (await response.json().catch(() => null)) as {
    token?: unknown;
  } | null;
  if (!response.ok || typeof body?.token !== "string")
    return { status: "unreachable" };
  return body.token;
}

/** Sign the widget in once (see the module notes). `earlier` is the current session
 *  token, sent when renewing an anonymous visitor's session. */
export async function signIn(
  options: { widgetId: string; tokenUrl: string | null },
  earlier: string | null = null,
): Promise<SignInResult> {
  let token: string | null = null;
  if (options.tokenUrl) {
    const found = await hostToken(options.tokenUrl);
    if (typeof found !== "string") return found;
    token = found;
  }
  let response: Response;
  try {
    response = await fetch(apiUrl("/api/widget/session"), {
      method: "POST",
      credentials: "omit",
      headers: {
        "Content-Type": "application/json",
        ...(earlier && !token ? { Authorization: `Bearer ${earlier}` } : {}),
      },
      body: JSON.stringify(
        token
          ? { widget_id: options.widgetId, token }
          : { widget_id: options.widgetId },
      ),
    });
  } catch {
    return { status: "unreachable" };
  }
  const body = (await response.json().catch(() => null)) as
    (WidgetSession & { message?: string }) | null;
  // Lumen answered but said no (401/403 refusals, or a request it can't accept): show its
  // words. Only no answer, server errors, timeouts and rate limits are "unreachable".
  const refused =
    response.status >= 400 &&
    response.status < 500 &&
    response.status !== 408 &&
    response.status !== 429;
  if (refused)
    return {
      status: "refused",
      message: body?.message ?? "This widget can't sign you in.",
    };
  if (!response.ok || !body?.token) return { status: "unreachable" };
  return { status: "ready", token: body.token, expiresIn: body.expires_in };
}

/** Same-site Lumen sign-in (no widget-id): the cookie, and the CSRF token from /api/me. */
async function sameSite(): Promise<SignInResult> {
  try {
    const { data, response } = await api.GET("/api/me");
    if (data) {
      setCsrfToken(data.csrf_token);
      return { status: "ready" };
    }
    return { status: response.status === 401 ? "signed-out" : "unreachable" };
  } catch (error) {
    return {
      status:
        error instanceof ApiError && error.status === 401
          ? "signed-out"
          : "unreachable",
    };
  }
}

/** The widget's sign-in state, renewed before it ends; `retry` signs in again. */
export function useSession(options: {
  widgetId: string | null;
  tokenUrl: string | null;
}): { session: SignInResult; retry: () => void } {
  const [session, setSession] = useState<SignInResult>({ status: "loading" });
  const [attempt, setAttempt] = useState(0);
  const current = useRef<string | null>(null);
  const { widgetId, tokenUrl } = options;

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const run = async () => {
      const result = widgetId
        ? await signIn({ widgetId, tokenUrl }, current.current)
        : await sameSite();
      if (!active) return;
      if (result.token) {
        current.current = result.token;
        setBearerToken(result.token);
      }
      if (result.expiresIn) {
        timer = setTimeout(() => void run(), renewIn(result.expiresIn));
      }
      // A failed renewal shows its message; the chat comes back with Try again.
      setSession({ status: result.status, message: result.message });
    };
    void run();
    return () => {
      active = false;
      if (timer) clearTimeout(timer);
    };
  }, [widgetId, tokenUrl, attempt]);

  const retry = useCallback(() => {
    setSession({ status: "loading" });
    setAttempt((n) => n + 1);
  }, []);
  return { session, retry };
}
