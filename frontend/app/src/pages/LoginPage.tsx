import { ApiError, Button, Input, Label, Toaster } from "@lumen/shared";
import { useQueryClient } from "@tanstack/react-query";
import { useNavigate, useSearch } from "@tanstack/react-router";
import { type FormEvent, useState } from "react";

import { safeRedirect, signIn } from "../auth";

/** Sign in with a local account (task 2.4). Errors are shown here, in plain words. */
export function LoginPage() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { redirect } = useSearch({ from: "/login" });
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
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
      </form>
      <Toaster />
    </main>
  );
}
