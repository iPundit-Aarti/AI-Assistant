import { Button, PageHeader, Skeleton } from "@lumen/shared";
import { useQuery } from "@tanstack/react-query";
import { Link, useRouteContext } from "@tanstack/react-router";
import { useId } from "react";

import { sourcesQuery, waitingJobsQuery } from "./queries";

/** Portal home: the health of ingestion at a glance (DESIGN §17.3). Usage and quality
 * cards (questions per day, satisfaction) come with chat. */
export function HomePage() {
  const { me } = useRouteContext({ from: "/portal" });
  const sources = useQuery(sourcesQuery);
  const jobs = useQuery(waitingJobsQuery);

  const count = (status: string) =>
    (sources.data ?? []).reduce(
      (sum, source) => sum + (source.document_counts[status] ?? 0),
      0,
    );
  const syncing = (jobs.data ?? []).filter(
    (job) => job.kind === "sync_connector",
  ).length;
  const loading = sources.isPending || jobs.isPending;
  const name = me.user.display_name || me.user.email;

  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-6">
      <PageHeader title="Home" description={`Signed in as ${name}.`} />
      {!loading && (sources.data ?? []).length === 0 ? (
        <div className="flex flex-col items-start gap-3 rounded-card border border-border bg-surface-raised p-5">
          <h2 className="text-heading font-semibold">
            Start by adding a source
          </h2>
          <p className="text-muted">
            A source is where documents come from: files you upload, or a system
            Lumen reads.
          </p>
          <Button asChild>
            <Link to="/portal/sources/new">Add source</Link>
          </Button>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <Card
            title="Sources"
            value={(sources.data ?? []).length}
            loading={loading}
            note={syncing ? `${syncing} syncing now` : "None syncing now"}
          />
          <Card
            title="Documents waiting"
            value={count("queued") + count("processing")}
            loading={loading}
            note="Being read, checked and indexed"
          />
          <Card
            title="Held for review"
            value={count("held")}
            loading={loading}
            note="Personal data found: an admin decides"
          />
          <Card
            title="Failed"
            value={count("failed")}
            loading={loading}
            note="Could not be read; see each source's errors"
          />
          <Card
            title="Indexed"
            value={count("indexed")}
            loading={loading}
            note="Searchable"
          />
          <Card
            title="Jobs waiting"
            value={(jobs.data ?? []).length}
            loading={loading}
            note="Background work still to do"
          />
        </div>
      )}
    </div>
  );
}

function Card({
  title,
  value,
  note,
  loading,
}: {
  title: string;
  value: number;
  note: string;
  loading: boolean;
}) {
  const id = useId();
  return (
    <section
      aria-labelledby={id}
      className="flex flex-col gap-1 rounded-card border border-border bg-surface-raised p-5"
    >
      <h2 id={id} className="text-small font-medium text-muted">
        {title}
      </h2>
      {loading ? (
        <Skeleton className="h-8 w-16" />
      ) : (
        <p className="text-title font-semibold">{value}</p>
      )}
      <p className="text-small text-muted">{note}</p>
    </section>
  );
}
