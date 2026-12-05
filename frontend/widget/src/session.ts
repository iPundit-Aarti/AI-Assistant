/*
 * Is the person signed in to Lumen? In task 7.1 the widget uses the Lumen session of the
 * same site (the sign-in cookie); signing in with the host app's token is task 7.2.
 * `GET /api/me` also gives the CSRF token the chat's requests need.
 */
import { api, setCsrfToken } from "@lumen/shared";
import { useCallback, useEffect, useState } from "react";

export type Session = "loading" | "ready" | "signed-out" | "unreachable";

async function check(): Promise<Session> {
  try {
    const { data, response } = await api.GET("/api/me");
    if (data) {
      setCsrfToken(data.csrf_token);
      return "ready";
    }
    return response.status === 401 ? "signed-out" : "unreachable";
  } catch {
    return "unreachable";
  }
}

export function useSession(): { session: Session; retry: () => void } {
  const [session, setSession] = useState<Session>("loading");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let current = true;
    void check().then((found) => {
      if (current) setSession(found);
    });
    return () => {
      current = false;
    };
  }, [attempt]);
  const retry = useCallback(() => {
    setSession("loading");
    setAttempt((n) => n + 1);
  }, []);
  return { session, retry };
}
