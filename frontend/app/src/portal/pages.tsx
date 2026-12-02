import { Button, EmptyState, PageHeader } from "@lumen/shared";
import { Link } from "@tanstack/react-router";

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
