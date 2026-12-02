import {
  Button,
  EmptyState,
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
import { useMutation, useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";

import {
  DOCUMENT_STATUS,
  type Document,
  documentsQuery,
  principalLabel,
  sourcesQuery,
} from "../queries";

const PII_STATUSES = [
  "pending",
  "clean",
  "redacted",
  "held",
  "approved",
] as const;

/** Search, filter and open documents, with admin search for indexed passages. */
export function DocumentsPage() {
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [piiStatus, setPiiStatus] = useState("");
  const [sourceId, setSourceId] = useState("");
  const [offset, setOffset] = useState(0);
  const [question, setQuestion] = useState("");
  const sources = useQuery(sourcesQuery);
  const documents = useQuery(
    documentsQuery({
      q: q.trim() || undefined,
      status: (status || undefined) as Document["status"] | undefined,
      pii_status: (piiStatus || undefined) as
        Document["pii_status"] | undefined,
      source_id: sourceId || undefined,
      limit: 50,
      offset,
    }),
  );
  const search = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/admin/documents/search", {
          body: { question },
        }),
      ),
  });
  const items = documents.data?.items ?? [];

  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-6">
      <PageHeader
        title="Documents"
        description="Find documents, review their access and processing, or search indexed passages."
      />
      <section
        aria-label="Document filters"
        className="grid gap-3 md:grid-cols-4"
      >
        <div className="flex flex-col gap-1">
          <Label htmlFor="document-name">Document name or path</Label>
          <Input
            id="document-name"
            value={q}
            onChange={(event) => {
              setQ(event.target.value);
              setOffset(0);
            }}
          />
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="document-status">Status</Label>
          <select
            id="document-status"
            className="h-9 rounded-control border border-border-control bg-surface-raised px-3 text-body"
            value={status}
            onChange={(event) => {
              setStatus(event.target.value);
              setOffset(0);
            }}
          >
            <option value="">All statuses</option>
            {Object.entries(DOCUMENT_STATUS).map(([key, value]) => (
              <option key={key} value={key}>
                {value.label}
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="pii-status">Personal-data status</Label>
          <select
            id="pii-status"
            className="h-9 rounded-control border border-border-control bg-surface-raised px-3 text-body"
            value={piiStatus}
            onChange={(event) => {
              setPiiStatus(event.target.value);
              setOffset(0);
            }}
          >
            <option value="">All personal-data statuses</option>
            {PII_STATUSES.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="document-source">Source</Label>
          <select
            id="document-source"
            className="h-9 rounded-control border border-border-control bg-surface-raised px-3 text-body"
            value={sourceId}
            onChange={(event) => {
              setSourceId(event.target.value);
              setOffset(0);
            }}
          >
            <option value="">All sources</option>
            {(sources.data ?? []).map((source) => (
              <option key={source.id} value={source.id}>
                {source.name}
              </option>
            ))}
          </select>
        </div>
      </section>

      {documents.isPending ? (
        <Skeleton className="h-32" />
      ) : documents.isError ? (
        <p role="alert" className="text-danger-text">
          Documents could not be loaded: {documents.error.message}
        </p>
      ) : items.length === 0 ? (
        <EmptyState
          title="No documents found"
          description="Try changing the filters or add documents from a source."
        />
      ) : (
        <>
          <Table aria-label="Documents">
            <TableHeader>
              <TableRow>
                <TableHead>Document</TableHead>
                <TableHead>Source</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Who can see it</TableHead>
                <TableHead>Chunks</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {items.map((document) => {
                const statusInfo = DOCUMENT_STATUS[document.status];
                return (
                  <TableRow key={document.id}>
                    <TableCell>
                      <Link
                        to="/portal/documents/$documentId"
                        params={{ documentId: document.id }}
                        className="font-medium text-accent-text underline-offset-2 hover:underline"
                      >
                        {document.external_id}
                      </Link>
                      <p className="text-small text-muted">{document.title}</p>
                    </TableCell>
                    <TableCell>{document.source_name}</TableCell>
                    <TableCell>
                      <StatusChip tone={statusInfo?.tone ?? "neutral"}>
                        {statusInfo?.label ?? document.status}
                      </StatusChip>
                    </TableCell>
                    <TableCell>
                      {document.access.map(principalLabel).join(", ") ||
                        "Nobody"}
                    </TableCell>
                    <TableCell>{document.chunk_count}</TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
          <div className="flex items-center justify-between gap-3">
            <p className="text-small text-muted">
              Showing {offset + 1}–{offset + items.length} of{" "}
              {documents.data?.total ?? 0}
            </p>
            <div className="flex gap-2">
              <Button
                variant="secondary"
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - 50))}
              >
                Previous
              </Button>
              <Button
                variant="secondary"
                disabled={offset + items.length >= (documents.data?.total ?? 0)}
                onClick={() => setOffset(offset + 50)}
              >
                Next
              </Button>
            </div>
          </div>
        </>
      )}

      <section
        aria-labelledby="try-search-title"
        className="flex flex-col gap-3"
      >
        <h2 id="try-search-title" className="text-heading font-semibold">
          Try a search
        </h2>
        <form
          className="flex flex-wrap gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            search.mutate();
          }}
        >
          <Label htmlFor="document-search" className="sr-only">
            Try a search
          </Label>
          <Input
            id="document-search"
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            placeholder="Ask a question about indexed documents"
            className="max-w-xl"
          />
          <Button
            type="submit"
            loading={search.isPending}
            disabled={!question.trim()}
          >
            Search
          </Button>
        </form>
        {search.isError && (
          <p role="alert" className="text-danger-text">
            Search failed: {search.error.message}
          </p>
        )}
        {search.data && search.data.results.length === 0 && (
          <p role="status" className="text-muted">
            No indexed passages matched that search.
          </p>
        )}
        {search.data && search.data.results.length > 0 && (
          <Table aria-label="Search results">
            <TableHeader>
              <TableRow>
                <TableHead>Source</TableHead>
                <TableHead>Passage</TableHead>
                <TableHead>Who can see it</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {search.data.results.map((result) => (
                <TableRow
                  key={`${result.document_id}-${result.heading}-${result.page}`}
                >
                  <TableCell>
                    <Link
                      to="/portal/documents/$documentId"
                      params={{ documentId: result.document_id }}
                      className="text-accent-text underline-offset-2 hover:underline"
                    >
                      {result.title}
                    </Link>
                    <p className="text-small text-muted">
                      {result.source_name}
                    </p>
                  </TableCell>
                  <TableCell>
                    {result.heading && (
                      <p className="font-medium">{result.heading}</p>
                    )}
                    <p>{result.text}</p>
                  </TableCell>
                  <TableCell>
                    {result.access.map(principalLabel).join(", ") || "Nobody"}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </section>
    </div>
  );
}
