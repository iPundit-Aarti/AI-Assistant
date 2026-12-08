import {
  ApiError,
  Button,
  Input,
  Label,
  Toaster,
  api,
  apiUrl,
  call,
} from "@lumen/shared";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useSearch } from "@tanstack/react-router";
import { type FormEvent, useState } from "react";

import { safeRedirect, signIn } from "../auth";

// Why signing in with the company account failed (codes from the OIDC callback, task 4.1).
const OIDC_ERRORS: Record<string, string> = {
  oidc_denied: "Signing in was cancelled at your company's login page.",
  oidc_disabled: "Signing in with a company account is switched off.",
  oidc_unavailable:
    "Your company's login service can't be reached. Try again later.",
  oidc_email_missing:
    "Your company account has no verified email address, so Lumen can't find your account. Ask your administrator.",
  oidc_account_conflict:
    "Your email address is already linked to another company login. Ask your administrator.",
  oidc_account_inactive:
    "Your Lumen account is suspended. Ask your administrator.",
};
const OIDC_FAILED = "Signing in with your company account failed. Try again.";

/** Sign in with a local account (task 2.4) or the company account (task 4.1). Errors
 * are shown here, in plain words. */
export function LoginPage() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { redirect, error: oidcError } = useSearch({ from: "/login" });
  const options = useQuery({
    queryKey: ["auth-options"],
    queryFn: () => call(api.GET("/api/auth/options")),
    retry: false,
  });
  const oidcStart = apiUrl(
    `/api/auth/oidc/start?${new URLSearchParams({
      next: safeRedirect(redirect),
    }).toString()}`,
  );
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(
    oidcError ? (OIDC_ERRORS[oidcError] ?? OIDC_FAILED) : null,
  );
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await signIn(queryClient, email, password);
      await navigate({ to: safeRedirect(redirect) });
    } catch (failure) {
      setError(
        failure instanceof ApiError
          ? failure.message
          : "Signing in failed. Try again.",
      );
      setBusy(false);
    }
  }

  return (
    <main className="flex min-h-screen items-center justify-center bg-surface-sunken p-6 text-text">
      <form
        onSubmit={submit}
        className="flex w-full max-w-sm flex-col gap-5 rounded-card border border-border bg-surface-raised p-6"
      >
        <div className="flex flex-col gap-1">
          <h1 className="text-title font-semibold">Sign in to Lumen</h1>
          <p className="text-muted">
            Use the email and password of your Lumen account.
          </p>
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="email">Email</Label>
          <Input
            id="email"
            type="email"
            autoComplete="username"
            required
            value={email}
            onChange={(event) => setEmail(event.target.value)}
          />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="password">Password</Label>
          <Input
            id="password"
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </div>
        {error && (
          <p role="alert" className="text-small text-danger-text">
            {error}
          </p>
        )}
        <Button type="submit" loading={busy}>
          {busy ? "Signing in…" : "Sign in"}
        </Button>
        {options.data?.oidc_enabled && (
          <>
            <div className="flex items-center gap-3 text-small text-muted">
              <span className="h-px flex-1 bg-border" />
              or
              <span className="h-px flex-1 bg-border" />
            </div>
            <Button asChild variant="secondary">
              <a href={oidcStart}>Sign in with your company account</a>
            </Button>
          </>
        )}
      </form>
      <Toaster />
    </main>
  );
}
