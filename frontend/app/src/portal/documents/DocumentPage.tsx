import {
  Button,
  Input,
  Label,
  PageHeader,
  Skeleton,
  StatusChip,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  api,
  call,
} from "@lumen/shared";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "@tanstack/react-router";
import { useState } from "react";

import {
  type AccessExplanation,
  DOCUMENT_STATUS,
  accessExplanationQuery,
  documentQuery,
  principalLabel,
} from "../queries";

interface Position {
  type: string;
  start: number;
  end: number;
}

function highlight(text: string, positions: Position[]) {
  const spans = positions
    .filter((position) => position.start >= 0 && position.end > position.start)
    .sort((left, right) => left.start - right.start);
  const nodes = [];
  let cursor = 0;
  for (const [index, span] of spans.entries()) {
    const start = Math.max(cursor, span.start);
    const end = Math.min(text.length, span.end);
    if (start >= text.length || end <= start) continue;
    if (start > cursor) nodes.push(text.slice(cursor, start));
    nodes.push(
      <mark key={`${span.start}-${span.end}-${index}`} title={span.type}>
        {text.slice(start, end)}
      </mark>,
    );
    cursor = end;
  }
  if (cursor < text.length) nodes.push(text.slice(cursor));
  return nodes;
}

function principals(text: string): string[] {
  return text
    .split(",")
    .map((value) => value.trim())
    .filter(Boolean)
    .map((value) => (value.includes(":") ? value : `role:${value}`));
}

/** Document detail: preview, findings, chunks, access controls and audit history. */
export function DocumentPage() {
  const { documentId } = useParams({ from: "/portal/documents/$documentId" });
  const document = useQuery(documentQuery(documentId));
  const queryClient = useQueryClient();
  const [overrideText, setOverrideText] = useState<string | null>(null);
  const [restrictText, setRestrictText] = useState("");
  const [restricting, setRestricting] = useState(false);

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ["documents"] });
    void queryClient.invalidateQueries({ queryKey: ["review"] });
  };
  const action = useMutation({
    mutationFn: async (
      input:
        | { kind: "retry" | "exclude" | "include" }
        | { kind: "override"; access: string[] | null }
        | {
            kind: "decision";
            choice: "approve" | "redact" | "restrict" | "exclude";
            access?: string[];
          },
    ) => {
      if (input.kind === "decision") {
        return call(
          api.POST("/api/admin/review/{document_id}", {
            params: { path: { document_id: documentId } },
            body: { choice: input.choice, access: input.access ?? null },
          }),
        );
      }
      if (input.kind === "override") {
        return call(
          api.PUT("/api/admin/documents/{document_id}/access-override", {
            params: { path: { document_id: documentId } },
            body: { access: input.access },
          }),
        );
      }
      if (input.kind === "retry") {
        return call(
          api.POST("/api/admin/documents/{document_id}/retry", {
            params: { path: { document_id: documentId } },
          }),
        );
      }
      if (input.kind === "exclude") {
        return call(
          api.POST("/api/admin/documents/{document_id}/exclude", {
            params: { path: { document_id: documentId } },
          }),
        );
      }
      return call(
        api.POST("/api/admin/documents/{document_id}/include", {
          params: { path: { document_id: documentId } },
        }),
      );
    },
    onSuccess: refresh,
  });
  const info = document.data && DOCUMENT_STATUS[document.data.status];
  const preview = document.data?.review_preview?.text;
  const positions = document.data?.findings?.positions ?? [];

  if (document.isPending)
    return <Skeleton className="mx-auto h-40 max-w-5xl" />;
  if (document.isError) {
    return (
      <p role="alert" className="text-danger-text">
        Document could not be loaded: {document.error.message}
      </p>
    );
  }
  const data = document.data;
  const accessText = data.access_override?.join(", ") ?? "";

  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-6">
      <PageHeader
        title={data.title}
        description={`${data.source_name} · ${data.external_id}`}
        breadcrumbs={
          <nav aria-label="Breadcrumb" className="text-small">
            <Link to="/portal/documents" className="text-accent-text underline">
              Documents
            </Link>
          </nav>
        }
        actions={
          <StatusChip tone={info?.tone ?? "neutral"}>
            {info?.label ?? data.status}
          </StatusChip>
        }
      />
      {action.isError && (
        <p role="alert" className="text-danger-text">
          Action failed: {action.error.message}
        </p>
      )}

      {data.status === "held" && (
        <section
          aria-labelledby="review-actions-title"
          className="flex flex-col gap-3"
        >
          <h2 id="review-actions-title" className="text-heading font-semibold">
            Review decision
          </h2>
          <div className="flex flex-wrap gap-2">
            <Button
              disabled={action.isPending}
              onClick={() =>
                action.mutate({ kind: "decision", choice: "approve" })
              }
            >
              Approve and index
            </Button>
            <Button
              variant="secondary"
              disabled={action.isPending}
              onClick={() =>
                action.mutate({ kind: "decision", choice: "redact" })
              }
            >
              Redact and index
            </Button>
            {!restricting ? (
              <Button
                variant="secondary"
                disabled={action.isPending}
                onClick={() => setRestricting(true)}
              >
                Restrict and index
              </Button>
            ) : (
              <form
                className="flex flex-wrap items-end gap-2"
                onSubmit={(event) => {
                  event.preventDefault();
                  action.mutate({
                    kind: "decision",
                    choice: "restrict",
                    access: principals(restrictText),
                  });
                }}
              >
                <div className="flex flex-col gap-1">
                  <Label htmlFor="review-access">Roles or principals</Label>
                  <Input
                    id="review-access"
                    value={restrictText}
                    onChange={(event) => setRestrictText(event.target.value)}
                  />
                </div>
                <Button
                  type="submit"
                  disabled={action.isPending || !restrictText.trim()}
                >
                  Restrict and index
                </Button>
              </form>
            )}
            <Button
              variant="danger"
              disabled={action.isPending}
              onClick={() =>
                action.mutate({ kind: "decision", choice: "exclude" })
              }
            >
              Exclude
            </Button>
          </div>
        </section>
      )}

      <section aria-labelledby="preview-title" className="flex flex-col gap-3">
        <h2 id="preview-title" className="text-heading font-semibold">
          Document preview
        </h2>
        {preview ? (
          <pre className="max-h-96 overflow-auto whitespace-pre-wrap rounded-card border border-border bg-surface-raised p-4 text-small">
            {highlight(preview, positions)}
          </pre>
        ) : data.chunks.length ? (
          <div className="flex flex-col gap-3">
            {data.chunks.map((chunk) => (
              <article
                key={chunk.id}
                className="rounded-card border border-border bg-surface-raised p-4"
              >
                {chunk.heading && (
                  <h3 className="mb-2 font-medium">{chunk.heading}</h3>
                )}
                <p className="whitespace-pre-wrap">{chunk.text}</p>
              </article>
            ))}
          </div>
        ) : (
          <p className="text-muted">
            No preview is available for this document.
          </p>
        )}
        {data.review_preview?.truncated && (
          <p className="text-small text-muted">
            The held-document preview is capped; not all extracted text is
            shown.
          </p>
        )}
      </section>

      <section aria-labelledby="findings-title" className="flex flex-col gap-3">
        <h2 id="findings-title" className="text-heading font-semibold">
          Personal-data findings
        </h2>
        {data.findings ? (
          <ul className="list-inside list-disc">
            {Object.entries(data.findings.counts).map(([type, count]) => (
              <li key={type}>
                {type}: {count}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-muted">No findings are recorded.</p>
        )}
      </section>

      <section aria-labelledby="access-title" className="flex flex-col gap-3">
        <h2 id="access-title" className="text-heading font-semibold">
          Access
        </h2>
        <p>
          {data.access.map(principalLabel).join(", ") || "Nobody"} ·{" "}
          {data.access_from}
        </p>
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            action.mutate({
              kind: "override",
              access: overrideText?.trim() ? principals(overrideText) : null,
            });
          }}
        >
          <div className="flex flex-col gap-1">
            <Label htmlFor="access-override">
              Access override roles or principals
            </Label>
            <Input
              id="access-override"
              value={overrideText ?? accessText}
              onChange={(event) => setOverrideText(event.target.value)}
              placeholder="Leave empty to remove the override"
            />
          </div>
          <Button type="submit" variant="secondary" disabled={action.isPending}>
            Save access
          </Button>
        </form>
        <WhyCanTheySeeIt documentId={documentId} />
      </section>

      <section
        aria-labelledby="document-actions-title"
        className="flex flex-col gap-3"
      >
        <h2 id="document-actions-title" className="text-heading font-semibold">
          Document actions
        </h2>
        <div className="flex flex-wrap gap-2">
          <Button
            variant="secondary"
            disabled={
              action.isPending || ["deleted", "excluded"].includes(data.status)
            }
            onClick={() => action.mutate({ kind: "retry" })}
          >
            Retry processing
          </Button>
          {data.status === "excluded" ? (
            <Button
              variant="secondary"
              disabled={action.isPending}
              onClick={() => action.mutate({ kind: "include" })}
            >
              Include again
            </Button>
          ) : (
            <Button
              variant="danger"
              disabled={action.isPending || data.status === "deleted"}
              onClick={() => action.mutate({ kind: "exclude" })}
            >
              Exclude document
            </Button>
          )}
        </div>
      </section>

      <section aria-label="Chunks" className="flex flex-col gap-3">
        <h2 className="text-heading font-semibold">
          Chunks ({data.chunk_count})
        </h2>
        <Table aria-label="Document chunks">
          <TableHeader>
            <TableRow>
              <TableHead>Position</TableHead>
              <TableHead>Heading</TableHead>
              <TableHead>Page</TableHead>
              <TableHead>Access</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {data.chunks.map((chunk) => (
              <TableRow key={chunk.id}>
                <TableCell>{chunk.position}</TableCell>
                <TableCell>{chunk.heading ?? "—"}</TableCell>
                <TableCell>{chunk.page ?? "—"}</TableCell>
                <TableCell>
                  {chunk.access.map(principalLabel).join(", ") || "Nobody"}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </section>

      <section aria-label="History" className="flex flex-col gap-3">
        <h2 className="text-heading font-semibold">History</h2>
        {data.history.length ? (
          <ol className="flex flex-col gap-2">
            {data.history.map((event) => (
              <li key={event.id} className="border-l-2 border-border pl-3">
                <p className="font-medium">{event.action}</p>
                <p className="text-small text-muted">
                  {new Date(event.at).toLocaleString()}
                  {Object.keys(event.details).length > 0 &&
                    ` · ${JSON.stringify(event.details)}`}
                </p>
              </li>
            ))}
          </ol>
        ) : (
          <p className="text-muted">No history recorded.</p>
        )}
      </section>
    </div>
  );
}

const STEP_NAMES: Record<AccessExplanation["steps"][number]["name"], string> = {
  override: "Set on this document",
  source_permissions: "The source's own permissions",
  rule: "Folder rule",
  default: "The source's default access",
};

function stepState(step: AccessExplanation["steps"][number]): string {
  const who = (access: string[] | null) =>
    access?.length ? access.map(principalLabel).join(", ") : "nobody";
  if (step.used) return `Decides: ${who(step.access)}.`;
  if (step.applies)
    return `Would give ${who(step.access)}, but an earlier step decides.`;
  if (step.name === "override") return "Not set.";
  if (step.name === "source_permissions")
    return "Not used: this source uses portal rules.";
  if (step.name === "rule") return "No folder rule matches this document.";
  return "Not used.";
}

/** "Why can these people see it?" (DESIGN §6.3, §17.3): the steps of the access
 * decision in order, which one decided, and who each entry covers today. */
function WhyCanTheySeeIt({ documentId }: { documentId: string }) {
  const why = useQuery(accessExplanationQuery(documentId));
  if (why.isPending) return <Skeleton className="h-24" />;
  if (why.isError) {
    return (
      <p role="alert" className="text-danger-text">
        The access explanation could not be loaded: {why.error.message}
      </p>
    );
  }
  const data = why.data;
  return (
    <div className="flex flex-col gap-3">
      <h3 className="font-semibold">Why can these people see it?</h3>
      {data.update_pending && (
        <StatusChip tone="working" className="self-start">
          A rule changed: access is being updated
        </StatusChip>
      )}
      {data.warning && (
        <p role="status" className="text-warning-text">
          {data.warning}
        </p>
      )}
      <ol className="flex list-decimal flex-col gap-1 pl-5">
        {data.steps.map((step) => (
          <li
            key={step.name}
            className={step.used ? "font-medium" : "text-muted"}
          >
            {STEP_NAMES[step.name]}
            {step.rule_prefix !== null && step.rule_prefix !== undefined
              ? ` ${step.rule_prefix || "(whole source)"}`
              : ""}
            : {stepState(step)}
          </li>
        ))}
      </ol>
      <p className="text-small text-muted">
        The first step that is set decides. People see the document if they have
        any one of the entries below.
      </p>
      {data.principals.length > 0 && (
        <Table aria-label="Who the access covers">
          <TableHeader>
            <TableRow>
              <TableHead>Access entry</TableHead>
              <TableHead>Who that is</TableHead>
              <TableHead>People now</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {data.principals.map((item) => (
              <TableRow key={item.principal}>
                <TableCell>{principalLabel(item.principal)}</TableCell>
                <TableCell>
                  {item.known ? item.name : `No such ${item.kind} in Lumen yet`}
                  {item.through.length > 0 && (
                    <div className="text-small text-muted">
                      Also everyone in: {item.through.join(", ")}
                    </div>
                  )}
                </TableCell>
                <TableCell>
                  {item.kind === "public"
                    ? `${item.people} and anonymous visitors`
                    : item.people}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </div>
  );
}
