// View as (DESIGN §6.5): search exactly as one person would, and see which of their
// roles or groups let them see each passage. Every use is recorded in the audit log.
import {
  Button,
  Combobox,
  EmptyState,
  Input,
  Label,
  StatusChip,
  api,
  call,
} from "@lumen/shared";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";

import {
  PERSON_STATUS,
  type ViewAs,
  peopleQuery,
  personLabel,
  principalLabel,
} from "../queries";

export function ViewAsTab({
  userId,
  onUserChange,
}: {
  userId?: string;
  onUserChange: (userId: string) => void;
}) {
  const people = useQuery(peopleQuery(""));
  const [question, setQuestion] = useState("");
  const run = useMutation({
    mutationFn: (input: { user: string; question: string }) =>
      call(
        api.POST("/api/admin/access/view-as", {
          body: { user_id: input.user, question: input.question },
        }),
      ),
  });
  const options = (people.data?.items ?? []).map((person) => ({
    value: person.id,
    label: personLabel(person),
  }));
  const ready = Boolean(userId && question.trim());

  return (
    <div className="flex flex-col gap-6 pt-4">
      <p className="text-muted">
        Search as someone else to check what they can find before going live, or
        to answer “why can (or can’t) this person see it?”. Each search is
        recorded in the audit log.
      </p>
      <form
        aria-label="View as"
        className="flex flex-wrap items-end gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          if (userId && question.trim())
            run.mutate({ user: userId, question: question.trim() });
        }}
      >
        <div className="flex min-w-64 flex-col gap-1">
          <Label htmlFor="view-as-person">Person</Label>
          <Combobox
            id="view-as-person"
            label="Person"
            options={options}
            value={userId ?? ""}
            onValueChange={(value) => {
              run.reset();
              onUserChange(value);
            }}
            placeholder="Choose a person"
            searchPlaceholder="Search people…"
          />
        </div>
        <div className="flex min-w-72 flex-1 flex-col gap-1">
          <Label htmlFor="view-as-question">Question</Label>
          <Input
            id="view-as-question"
            value={question}
            maxLength={500}
            onChange={(event) => setQuestion(event.target.value)}
            placeholder="What is the travel policy for hotels?"
          />
        </div>
        <Button type="submit" disabled={!ready} loading={run.isPending}>
          {run.isPending ? "Searching…" : "Search as this person"}
        </Button>
      </form>
      {run.data && <ViewAsResults data={run.data} />}
    </div>
  );
}

function ViewAsResults({ data }: { data: ViewAs }) {
  const status = PERSON_STATUS[data.user.status];
  return (
    <section aria-labelledby="view-as-results" className="flex flex-col gap-4">
      <div className="flex flex-col gap-1">
        <h2 id="view-as-results" className="text-heading font-semibold">
          What {data.user.display_name ?? data.user.email} would find
        </h2>
        <p className="flex flex-wrap items-center gap-2 text-small text-muted">
          {data.user.status !== "active" && (
            <StatusChip tone={status?.tone ?? "neutral"}>
              {status?.label ?? data.user.status}
            </StatusChip>
          )}
          <span>
            Searches as:{" "}
            {data.principals.length
              ? data.principals.map(principalLabel).join(", ")
              : "nothing (this account can't see any document)"}
          </span>
        </p>
      </div>
      {data.results.length === 0 ? (
        <EmptyState
          title="Nothing found"
          description={
            data.principals.length
              ? "This person can't see any passage that matches. Check the document's access, or the person's roles and groups."
              : "Suspended and deleted accounts can't see any document."
          }
        />
      ) : (
        <ol className="flex flex-col gap-3">
          {data.results.map((result) => (
            <li
              key={result.chunk_id}
              className="flex flex-col gap-1 rounded-control border border-border p-3"
            >
              <Link
                to="/portal/documents/$documentId"
                params={{ documentId: result.document_id }}
                className="font-medium text-accent-text underline-offset-2 hover:underline"
              >
                {result.title}
              </Link>
              {result.heading && (
                <span className="text-small text-muted">{result.heading}</span>
              )}
              <p className="line-clamp-3">{result.text}</p>
              <p className="text-small text-muted">
                Visible because of:{" "}
                {result.granted_by.map(principalLabel).join(", ")} · Access
                comes from {result.access_from}
              </p>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
