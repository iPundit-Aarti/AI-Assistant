// Audit (DESIGN §17.3, §19.1, task 6.2): search the audit log and export it as CSV.
// The log is append-only; details never hold message text or personal values.
import {
  Button,
  EmptyState,
  Input,
  Label,
  PageHeader,
  Skeleton,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  apiUrl,
  buttonVariants,
} from "@lumen/shared";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";

import { type AuditFilters, auditActionsQuery, auditQuery } from "../queries";

const PAGE = 50;
const SELECT =
  "min-h-10 rounded-control border border-border bg-surface px-3 py-2 text-text";

/** A date from a date field as the start of that day in the browser's time zone. */
function startOfDay(value: string): string | undefined {
  return value ? new Date(`${value}T00:00:00`).toISOString() : undefined;
}

/** The day after, so "until 5 May" includes all of 5 May. */
function endOfDay(value: string): string | undefined {
  if (!value) return undefined;
  const day = new Date(`${value}T00:00:00`);
  day.setDate(day.getDate() + 1);
  return day.toISOString();
}

function exportUrl(filters: AuditFilters): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) {
    if (key !== "limit" && key !== "offset" && value)
      params.set(key, String(value));
  }
  const query = params.toString();
  return apiUrl(`/api/admin/audit/export${query ? `?${query}` : ""}`);
}

export function AuditPage() {
  const actions = useQuery(auditActionsQuery);
  const [q, setQ] = useState("");
  const [action, setAction] = useState("");
  const [actor, setActor] = useState("");
  const [since, setSince] = useState("");
  const [until, setUntil] = useState("");
  const [filters, setFilters] = useState<AuditFilters>({});
  const [offset, setOffset] = useState(0);
  const audit = useQuery({
    ...auditQuery({ ...filters, limit: PAGE, offset }),
    placeholderData: keepPreviousData,
  });

  function search(event: FormEvent) {
    event.preventDefault();
    setOffset(0);
    setFilters({
      q: q.trim() || undefined,
      action: action || undefined,
      actor: actor.trim() || undefined,
      since: startOfDay(since),
      until: endOfDay(until),
    });
  }

  const total = audit.data?.total ?? 0;
  const items = audit.data?.items ?? [];

  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-6">
      <PageHeader
        title="Audit"
        description="Sign-ins, admin changes, searches and tool calls. Entries can't be changed or deleted."
        actions={
          <a
            href={exportUrl(filters)}
            download
            className={buttonVariants({ variant: "secondary" })}
          >
            Export CSV
          </a>
        }
      />
      <form
        aria-label="Search the audit log"
        className="grid gap-3 md:grid-cols-3 lg:grid-cols-6"
        onSubmit={search}
      >
        <div className="flex flex-col gap-1 lg:col-span-2">
          <Label htmlFor="audit-q">Search</Label>
          <Input
            id="audit-q"
            type="search"
            value={q}
            placeholder="source, settings:email, …"
            onChange={(event) => setQ(event.target.value)}
          />
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="audit-action">Action</Label>
          <select
            id="audit-action"
            className={SELECT}
            value={action}
            onChange={(event) => setAction(event.target.value)}
          >
            <option value="">Any</option>
            {(actions.data ?? []).map((name) => (
              <option key={name}>{name}</option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="audit-actor">Who (email)</Label>
          <Input
            id="audit-actor"
            value={actor}
            onChange={(event) => setActor(event.target.value)}
          />
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="audit-since">From</Label>
          <Input
            id="audit-since"
            type="date"
            value={since}
            onChange={(event) => setSince(event.target.value)}
          />
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="audit-until">Until</Label>
          <Input
            id="audit-until"
            type="date"
            value={until}
            onChange={(event) => setUntil(event.target.value)}
          />
        </div>
        <div className="md:col-span-3 lg:col-span-6">
          <Button type="submit">Search</Button>
        </div>
      </form>
      {audit.isPending ? (
        <Skeleton className="h-64" />
      ) : audit.isError ? (
        <p role="alert" className="text-danger-text">
          The audit log could not be loaded: {audit.error.message}
        </p>
      ) : items.length === 0 ? (
        <EmptyState
          title="No entries"
          description="Nothing in the audit log matches this search."
        />
      ) : (
        <>
          <Table aria-label="Audit entries">
            <TableHeader>
              <TableRow>
                <TableHead>When</TableHead>
                <TableHead>Who</TableHead>
                <TableHead>Action</TableHead>
                <TableHead>Target</TableHead>
                <TableHead>Details</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {items.map((entry) => (
                <TableRow key={entry.id}>
                  <TableCell className="whitespace-nowrap">
                    {new Date(entry.at).toLocaleString()}
                  </TableCell>
                  <TableCell>
                    {entry.actor_email ??
                      (entry.actor_id ? "Deleted account" : "System")}
                  </TableCell>
                  <TableCell>
                    <code>{entry.action}</code>
                  </TableCell>
                  <TableCell className="break-all">
                    {entry.target ?? ""}
                  </TableCell>
                  <TableCell className="max-w-md break-all text-small text-muted">
                    {Object.keys(entry.details).length > 0
                      ? JSON.stringify(entry.details)
                      : ""}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <nav
            aria-label="Audit pages"
            className="flex flex-wrap items-center gap-3"
          >
            <Button
              variant="secondary"
              disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - PAGE))}
            >
              Newer
            </Button>
            <span className="text-small text-muted">
              {(offset + 1).toLocaleString()}–
              {Math.min(offset + PAGE, total).toLocaleString()} of{" "}
              {total.toLocaleString()}
            </span>
            <Button
              variant="secondary"
              disabled={offset + PAGE >= total}
              onClick={() => setOffset(offset + PAGE)}
            >
              Older
            </Button>
          </nav>
        </>
      )}
    </div>
  );
}
