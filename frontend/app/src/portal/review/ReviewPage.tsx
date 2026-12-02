import {
  Button,
  Checkbox,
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
  api,
  call,
} from "@lumen/shared";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";

import { reviewQuery } from "../queries";

type Choice = "approve" | "redact" | "restrict" | "exclude";

function principals(text: string): string[] {
  return text
    .split(",")
    .map((value) => value.trim())
    .filter(Boolean)
    .map((value) => (value.includes(":") ? value : `role:${value}`));
}

/** Held documents and individual or bulk PII-review decisions. */
export function ReviewPage() {
  const held = useQuery(reviewQuery);
  const queryClient = useQueryClient();
  const [selected, setSelected] = useState<string[]>([]);
  const [choice, setChoice] = useState<Choice>("approve");
  const [access, setAccess] = useState("");
  const decision = useMutation({
    mutationFn: async (input: { choice: Choice; documentIds: string[] }) => {
      const body = {
        choice: input.choice,
        access: input.choice === "restrict" ? principals(access) : null,
      };
      if (input.documentIds.length === 1) {
        return call(
          api.POST("/api/admin/review/{document_id}", {
            params: { path: { document_id: input.documentIds[0] ?? "" } },
            body,
          }),
        );
      }
      return call(
        api.POST("/api/admin/review/bulk", {
          body: { ...body, document_ids: input.documentIds },
        }),
      );
    },
    onSuccess: () => {
      setSelected([]);
      void queryClient.invalidateQueries({ queryKey: ["review"] });
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
    },
  });
  const items = held.data?.items ?? [];

  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-6">
      <PageHeader
        title="Review"
        description="Review documents held for personal-data findings before they are indexed."
      />
      {decision.isError && (
        <p role="alert" className="text-danger-text">
          Decision failed: {decision.error.message}
        </p>
      )}
      {held.isPending ? (
        <Skeleton className="h-32" />
      ) : held.isError ? (
        <p role="alert" className="text-danger-text">
          The review queue could not be loaded: {held.error.message}
        </p>
      ) : items.length === 0 ? (
        <EmptyState
          title="Nothing to review"
          description="Documents held for personal-data findings will appear here."
        />
      ) : (
        <>
          <form
            className="flex flex-wrap items-end gap-3"
            onSubmit={(event) => {
              event.preventDefault();
              if (selected.length)
                decision.mutate({ choice, documentIds: selected });
            }}
          >
            <div className="flex flex-col gap-1">
              <Label htmlFor="bulk-choice">
                Decision for selected documents
              </Label>
              <select
                id="bulk-choice"
                className="h-9 rounded-control border border-border-control bg-surface-raised px-3 text-body"
                value={choice}
                onChange={(event) => setChoice(event.target.value as Choice)}
              >
                <option value="approve">Approve</option>
                <option value="redact">Redact</option>
                <option value="restrict">Restrict</option>
                <option value="exclude">Exclude</option>
              </select>
            </div>
            {choice === "restrict" && (
              <div className="flex flex-col gap-1">
                <Label htmlFor="bulk-access">Roles or principals</Label>
                <Input
                  id="bulk-access"
                  value={access}
                  onChange={(event) => setAccess(event.target.value)}
                />
              </div>
            )}
            <Button
              type="submit"
              disabled={
                !selected.length ||
                decision.isPending ||
                (choice === "restrict" && !access.trim())
              }
            >
              Apply to selected ({selected.length})
            </Button>
          </form>
          <Table aria-label="Review queue">
            <TableHeader>
              <TableRow>
                <TableHead>Select</TableHead>
                <TableHead>Document</TableHead>
                <TableHead>Findings</TableHead>
                <TableHead>Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {items.map((item) => (
                <TableRow key={item.id}>
                  <TableCell>
                    <Checkbox
                      aria-label={`Select ${item.external_id}`}
                      checked={selected.includes(item.id)}
                      onCheckedChange={(checked) =>
                        setSelected((current) =>
                          checked
                            ? [...new Set([...current, item.id])]
                            : current.filter((id) => id !== item.id),
                        )
                      }
                    />
                  </TableCell>
                  <TableCell>
                    <Link
                      to="/portal/documents/$documentId"
                      params={{ documentId: item.id }}
                      className="font-medium text-accent-text underline-offset-2 hover:underline"
                    >
                      {item.external_id}
                    </Link>
                    <p className="text-small text-muted">
                      {item.title} · {item.source_name}
                    </p>
                  </TableCell>
                  <TableCell>
                    {Object.entries(item.findings?.counts ?? {})
                      .map(([type, count]) => `${type}: ${count}`)
                      .join(", ") || "Review required"}
                  </TableCell>
                  <TableCell>
                    <div className="flex flex-wrap gap-1">
                      {(
                        ["approve", "redact", "restrict", "exclude"] as const
                      ).map((nextChoice) => (
                        <Button
                          key={nextChoice}
                          size="sm"
                          variant={
                            nextChoice === "exclude" ? "danger" : "secondary"
                          }
                          disabled={
                            decision.isPending ||
                            (nextChoice === "restrict" && !access.trim())
                          }
                          onClick={() =>
                            decision.mutate({
                              choice: nextChoice,
                              documentIds: [item.id],
                            })
                          }
                        >
                          {nextChoice === "approve"
                            ? "Approve"
                            : nextChoice === "redact"
                              ? "Redact"
                              : nextChoice === "restrict"
                                ? "Restrict"
                                : "Exclude"}
                        </Button>
                      ))}
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </>
      )}
    </div>
  );
}
