import { Button, EmptyState, Toaster, cn, focusRing } from "@lumen/shared";
import { useQueryClient } from "@tanstack/react-query";
import {
  Link,
  Outlet,
  useNavigate,
  useRouteContext,
} from "@tanstack/react-router";
import { useState } from "react";

import { signOut } from "../auth";
import { availableSections } from "./sections";

/** The portal frame: navigation of the sections that exist, who is signed in, sign out. */
export function PortalLayout() {
  const { me } = useRouteContext({ from: "/portal" });
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [leaving, setLeaving] = useState(false);

  async function leave() {
    setLeaving(true);
    try {
      await signOut(queryClient);
    } finally {
      await navigate({ to: "/login", search: {} });
    }
  }

  const signOutButton = (
    <Button variant="secondary" size="sm" loading={leaving} onClick={leave}>
      {leaving ? "Signing out…" : "Sign out"}
    </Button>
  );

  if (!me.user.is_admin) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-surface p-6 text-text">
        <EmptyState
          title="The portal is for administrators"
          description={`You are signed in as ${me.user.email}, which is not an administrator account. Ask an administrator if you need access.`}
          action={
            <div className="flex gap-2">
              <Button asChild>
                <Link to="/chat">Open the chat</Link>
              </Button>
              {signOutButton}
            </div>
          }
        />
      </main>
    );
  }

  return (
    <div className="flex min-h-screen bg-surface text-text">
      <aside className="flex w-60 shrink-0 flex-col gap-6 border-r border-border bg-surface-sunken p-4">
        <p className="px-2 text-heading font-semibold">Lumen</p>
        <nav aria-label="Portal">
          <ul className="flex flex-col gap-1">
            {availableSections().map(({ label, to, icon: Icon }) => (
              <li key={to}>
                <Link
                  to={to}
                  activeOptions={{ exact: to === "/portal" }}
                  className={cn(
                    "flex items-center gap-2 rounded-control px-2 py-1.5 text-muted hover:bg-surface-hover hover:text-text",
                    "data-[status=active]:bg-accent-subtle data-[status=active]:text-accent-text",
                    focusRing,
                  )}
                >
                  <Icon className="size-4" aria-hidden="true" />
                  {label}
                </Link>
              </li>
            ))}
          </ul>
        </nav>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center justify-end gap-3 border-b border-border px-6 py-3">
          {me.user.is_agent && (
            <Button asChild variant="ghost" size="sm">
              <Link to="/agent">Agent console</Link>
            </Button>
          )}
          <Button asChild variant="ghost" size="sm">
            <Link to="/chat">Open the chat</Link>
          </Button>
          <span className="text-small text-muted">{me.user.email}</span>
          {signOutButton}
        </header>
        <main className="flex-1 p-6">
          <Outlet />
        </main>
        <Toaster />
      </div>
    </div>
  );
}
