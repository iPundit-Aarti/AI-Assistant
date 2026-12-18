// The person's settings, /me (task 9.1, DESIGN §1, §14.1): memory switches, what the
// assistant remembers (delete one or all), memory per conversation, and a download of
// all their data.
import {
  Button,
  ConsentSwitches,
  type ConsentChoice,
  type Conversation,
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  EmptyState,
  PageHeader,
  Skeleton,
  Switch,
  Toaster,
  api,
  call,
  saveConsent,
  toast,
} from "@lumen/shared";
import type { Schema } from "@lumen/shared";
import {
  queryOptions,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { type ReactNode, useState } from "react";

import { conversationsQuery } from "../chat/queries";
import { downloadJson, memoryCategoryLabel } from "./me";

type Memory = Schema<"MemoryOut">;

const consentQuery = queryOptions({
  queryKey: ["me", "consent"],
  queryFn: () => call(api.GET("/api/me/consent")),
});

const memoriesQuery = queryOptions({
  queryKey: ["me", "memories"],
  queryFn: () => call(api.GET("/api/me/memories")),
});

function Section({
  id,
  title,
  description,
  children,
}: {
  id: string;
  title: string;
  description: string;
  children: ReactNode;
}) {
  return (
    <section
      aria-labelledby={id}
      className="flex flex-col gap-4 rounded-card border border-border bg-surface-raised p-6"
    >
      <div className="flex flex-col gap-1">
        <h2 id={id} className="text-heading font-semibold">
          {title}
        </h2>
        <p className="text-small text-muted">{description}</p>
      </div>
      {children}
    </section>
  );
}

export function MePage() {
  return (
    <main className="min-h-dvh bg-surface text-text">
      <div className="mx-auto flex max-w-3xl flex-col gap-6 p-6">
        <PageHeader
          title="My settings"
          description="What the assistant may remember about you, and your data."
          actions={
            <Button asChild variant="secondary">
              <Link to="/chat">Back to the chat</Link>
            </Button>
          }
        />
        <MemoryChoices />
        <Memories />
        <ConversationMemory />
        <MyData />
      </div>
      <Toaster />
    </main>
  );
}

function MemoryChoices() {
  const consent = useQuery(consentQuery);
  return (
    <Section
      id="me-memory-heading"
      title="Memory"
      description="Both are off unless you switch them on. The assistant never remembers personal details."
    >
      {consent.isPending ? (
        <Skeleton className="h-24" />
      ) : consent.isError ? (
        <p role="alert">
          Your memory choices could not be loaded. Refresh and try again.
        </p>
      ) : !consent.data.available ? (
        <p>Memory is switched off in this installation.</p>
      ) : (
        <ChoicesForm
          key={`${consent.data.policy_version}-${consent.data.preferences}-${consent.data.work_context}`}
          consent={consent.data}
        />
      )}
    </Section>
  );
}

function ChoicesForm({ consent }: { consent: Schema<"ConsentOut"> }) {
  const queryClient = useQueryClient();
  const [choice, setChoice] = useState<ConsentChoice>({
    preferences: consent.preferences,
    work_context: consent.work_context,
  });
  const save = useMutation({
    mutationFn: () => saveConsent(choice, consent.policy_version),
    onSuccess: (saved) => {
      queryClient.setQueryData(consentQuery.queryKey, saved);
      toast.success("Your memory choices are saved.");
    },
    onError: () =>
      queryClient.invalidateQueries({ queryKey: ["me", "consent"] }),
  });
  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <p className="text-small whitespace-pre-wrap">{consent.policy_text}</p>
      <ConsentSwitches
        idPrefix="me-consent"
        choice={choice}
        onChange={setChoice}
      />
      {save.isError && (
        <p role="alert" className="text-danger-text">
          Your choices could not be saved: {save.error.message}
        </p>
      )}
      <Button type="submit" className="self-start" loading={save.isPending}>
        Save my choices
      </Button>
    </form>
  );
}

function Memories() {
  const queryClient = useQueryClient();
  const memories = useQuery(memoriesQuery);
  const [confirmAll, setConfirmAll] = useState(false);
  const refresh = () =>
    queryClient.invalidateQueries({ queryKey: ["me", "memories"] });
  const removeOne = useMutation({
    mutationFn: (memory: Memory) =>
      call(
        api.DELETE("/api/me/memories/{memory_id}", {
          params: { path: { memory_id: memory.id } },
        }),
      ),
    onSuccess: () => {
      toast.success("Memory deleted.");
      return refresh();
    },
    onError: (error) =>
      toast.error(`The memory could not be deleted: ${error.message}`),
  });
  const removeAll = useMutation({
    mutationFn: () => call(api.DELETE("/api/me/memories")),
    onSuccess: (result) => {
      setConfirmAll(false);
      toast.success(
        `${result.deleted} ${result.deleted === 1 ? "memory" : "memories"} deleted.`,
      );
      return refresh();
    },
  });
  const count = memories.data?.length ?? 0;

  return (
    <Section
      id="me-memories-heading"
      title="What the assistant remembers"
      description="It may use these in later conversations. Your current message always wins."
    >
      {memories.isPending ? (
        <Skeleton className="h-24" />
      ) : memories.isError ? (
        <p role="alert">
          Your memories could not be loaded. Refresh and try again.
        </p>
      ) : count === 0 ? (
        <EmptyState
          title="Nothing remembered"
          description="With memory switched on, things you mention about how you like answers or what you work on show up here."
        />
      ) : (
        <>
          <ul
            className="flex flex-col divide-y divide-border"
            aria-label="Memories"
          >
            {memories.data.map((memory) => (
              <li
                key={memory.id}
                className="flex items-start justify-between gap-4 py-3"
              >
                <div className="flex min-w-0 flex-col gap-0.5">
                  <span className="break-words">{memory.text}</span>
                  <span className="text-small text-muted">
                    {memoryCategoryLabel(memory.category)} · remembered{" "}
                    {new Date(memory.created_at).toLocaleDateString()}
                  </span>
                </div>
                <Button
                  variant="secondary"
                  size="sm"
                  aria-label={`Delete the memory: ${memory.text}`}
                  disabled={removeOne.isPending}
                  onClick={() => removeOne.mutate(memory)}
                >
                  Delete
                </Button>
              </li>
            ))}
          </ul>
          <Button
            variant="secondary"
            className="self-start"
            onClick={() => setConfirmAll(true)}
          >
            Delete all memories
          </Button>
        </>
      )}
      <Dialog open={confirmAll} onOpenChange={setConfirmAll}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Delete all memories?</DialogTitle>
            <DialogDescription>
              All {count} {count === 1 ? "memory" : "memories"} will be deleted.
              This can't be undone. Your memory switches stay as they are.
            </DialogDescription>
          </DialogHeader>
          {removeAll.isError && (
            <p role="alert" className="text-danger-text">
              The memories could not be deleted: {removeAll.error.message}
            </p>
          )}
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="secondary">Cancel</Button>
            </DialogClose>
            <Button
              variant="danger"
              loading={removeAll.isPending}
              onClick={() => removeAll.mutate()}
            >
              Delete all memories
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Section>
  );
}

function ConversationMemory() {
  const queryClient = useQueryClient();
  const conversations = useQuery(conversationsQuery);
  const change = useMutation({
    mutationFn: ({
      conversation,
      remember,
    }: {
      conversation: Conversation;
      remember: boolean;
    }) =>
      call(
        api.PATCH("/api/conversations/{conversation_id}", {
          params: { path: { conversation_id: conversation.id } },
          body: { remember },
        }),
      ),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: conversationsQuery.queryKey }),
    onError: (error) =>
      toast.error(`The conversation could not be changed: ${error.message}`),
  });

  return (
    <Section
      id="me-conversations-heading"
      title="Memory per conversation"
      description="Switch memory off for a conversation: nothing from it is remembered, and memories aren't used in it."
    >
      {conversations.isPending ? (
        <Skeleton className="h-24" />
      ) : conversations.isError ? (
        <p role="alert">
          Your conversations could not be loaded. Refresh and try again.
        </p>
      ) : conversations.data.length === 0 ? (
        <p className="text-muted">No conversations yet.</p>
      ) : (
        <ul
          className="flex flex-col divide-y divide-border"
          aria-label="Conversations"
        >
          {conversations.data.map((conversation) => {
            const title = conversation.title ?? "New conversation";
            return (
              <li
                key={conversation.id}
                className="flex items-center justify-between gap-4 py-2"
              >
                <span className="min-w-0 truncate">{title}</span>
                <Switch
                  checked={conversation.remember}
                  disabled={change.isPending}
                  aria-label={`Use memory in “${title}”`}
                  onCheckedChange={(remember) =>
                    change.mutate({ conversation, remember })
                  }
                />
              </li>
            );
          })}
        </ul>
      )}
    </Section>
  );
}

function MyData() {
  const exportData = useMutation({
    mutationFn: () => call(api.GET("/api/me/export")),
    onSuccess: (data) => {
      downloadJson(data, "lumen-my-data.json");
      toast.success("Your data is downloaded.");
    },
  });
  return (
    <Section
      id="me-data-heading"
      title="Your data"
      description="Download everything Lumen keeps about you: your memory choices, memories and conversations, as one JSON file."
    >
      {exportData.isError && (
        <p role="alert" className="text-danger-text">
          Your data could not be downloaded: {exportData.error.message}
        </p>
      )}
      <Button
        variant="secondary"
        className="self-start"
        loading={exportData.isPending}
        onClick={() => exportData.mutate()}
      >
        Download my data
      </Button>
    </Section>
  );
}
