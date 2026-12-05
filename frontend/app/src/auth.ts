// Who is signed in, signing in and out (task 2.4). The session cookie is HttpOnly, so
// the app learns about it only through `GET /api/me`, which also returns the CSRF token.
import { ApiError, api, call, setCsrfToken } from "@lumen/shared";
import type { Schema } from "@lumen/shared";
import { type QueryClient, queryOptions } from "@tanstack/react-query";

export type Me = Schema<"SessionOut">;

/** The signed-in user, or null when nobody is signed in. */
export const meQuery = queryOptions({
  queryKey: ["me"],
  queryFn: async (): Promise<Me | null> => {
    try {
      const me = await call(api.GET("/api/me"));
      setCsrfToken(me.csrf_token);
      return me;
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        setCsrfToken(null);
        return null;
      }
      throw error;
    }
  },
  staleTime: 60_000,
  retry: false,
});

export async function signIn(
  queryClient: QueryClient,
  email: string,
  password: string,
): Promise<Me> {
  const me = await call(
    api.POST("/api/auth/login", { body: { email, password } }),
  );
  setCsrfToken(me.csrf_token);
  queryClient.setQueryData(meQuery.queryKey, me);
  return me;
}

export async function signOut(queryClient: QueryClient): Promise<void> {
  try {
    await call(api.POST("/api/auth/logout"));
  } finally {
    setCsrfToken(null);
    queryClient.clear();
    queryClient.setQueryData(meQuery.queryKey, null);
  }
}

/** Where to go after signing in: only a path inside Lumen (never another site). Without
 * one, "/" opens the portal for admins and the chat for everyone else (task 6.1). */
export function safeRedirect(target: string | undefined): string {
  if (
    !target ||
    !target.startsWith("/") ||
    target.startsWith("//") ||
    target.startsWith("/\\")
  ) {
    return "/";
  }
  return target;
}
