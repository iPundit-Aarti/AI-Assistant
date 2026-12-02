import { Button, EmptyState, PageHeader } from "@lumen/shared";
import { Link, useRouteContext } from "@tanstack/react-router";

/** Portal home. The health and activity cards come with task 2.5 (DESIGN §17.3). */
export function HomePage() {
  const { me } = useRouteContext({ from: "/portal" });
  const name = me.user.display_name || me.user.email;
  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-6">
      <PageHeader title="Home" description={`Signed in as ${name}.`} />
      <EmptyState
        title="Nothing to show yet"
        description="Source health, documents waiting for review and jobs will appear here once sources are connected."
      />
    </div>
  );
}

/** An address inside the portal that has no page. */
export function PortalNotFound() {
  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-6">
      <PageHeader title="Page not found" />
      <EmptyState
        title="This page doesn't exist"
        description="The address may be mistyped, or the page may not be available in this version."
        action={
          <Button asChild variant="secondary">
            <Link to="/portal">Go to the portal home</Link>
          </Button>
        }
      />
    </div>
  );
}

/** An address outside every screen. */
export function NotFoundPage() {
  return (
    <main className="flex min-h-screen items-center justify-center bg-surface p-6 text-text">
      <EmptyState
        title="Page not found"
        description="This address isn't part of Lumen."
        action={
          <Button asChild variant="secondary">
            <Link to="/portal">Go to the portal</Link>
          </Button>
        }
      />
    </main>
  );
}
