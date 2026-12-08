/*
 * The agent console, `/agent` (task 10.3, DESIGN §15.3), for people with `is_agent`.
 *
 * Left: Available/Away, the queue (oldest first, with the wait and the reason; Pick, the
 * first agent to click wins) and the agent's own conversations. Centre: the chosen
 * conversation's transcript and the reply box with **Suggest reply** (a draft to edit,
 * never sent by itself), Reply, Return to assistant and Close. Right: a short AI
 * summary, the sources the assistant used and the shared notes.
 *
 * Live updates (`/api/live`) refresh the queue and the open conversation. While
 * Available, the browser notifies about new conversations in the queue and about anyone
 * waiting longer than `handover.wait_alert_seconds`.
 */
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  EmptyState,
  Label,
  Skeleton,
  StatusChip,
  Switch,
  Textarea,
  Toaster,
  cn,
  focusRing,
  openLive,
  toast,
} from "@lumen/shared";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Link,
  useNavigate,
  useRouteContext,
  useSearch,
} from "@tanstack/react-router";
import { ExternalLink, Headset, UserRound } from "lucide-react";
import { type KeyboardEvent, useEffect, useRef, useState } from "react";

import { signOut } from "../auth";
import {
  allowNotifications,
  dueAlerts,
  newArrivals,
  notify,
  waitText,
  waitedNow,
} from "./notify";
import {
  type AgentConversation,
  type Queue,
  accept,
  agentConversationQuery,
  close,
  giveBack,
  queueQuery,
  reply,
  saveNotes,
  setStatus,
  suggestReply,
  summarise,
} from "./queries";

const REASONS: Record<string, string> = {
  user_request: "Asked for a person",
  thumbs_down: "Bad answers",
  low_confidence: "Unsure answers",
  time_limit: "Long conversation",
};
const TICK_MS = 5_000;

export function AgentPage() {
  const { me } = useRouteContext({ from: "/agent" });
  if (!me.user.is_agent) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-surface p-6 text-text">
        <EmptyState
          title="The agent console is for support agents"
          description={`You are signed in as ${me.user.email}, which is not an agent account. Ask an administrator if you answer conversations handed over by the assistant.`}
          action={
            <Button asChild>
              <Link to="/chat">Open the chat</Link>
            </Button>
          }
        />
      </main>
    );
  }
  return <Console />;
}

function Console() {
  const { me } = useRouteContext({ from: "/agent" });
  const { c: selected } = useSearch({ from: "/agent" });
  const navigate = useNavigate({ from: "/agent" });
  const queryClient = useQueryClient();
  const queue = useQuery(queueQuery);
  const [leaving, setLeaving] = useState(false);
  const readAt = queue.dataUpdatedAt; // when the server counted the waits
  const now = useNow();
  const known = useRef<Set<string> | null>(null);
  const alerted = useRef(new Set<string>());
  const available = queue.data?.status === "available";

  const select = (id: string | undefined) =>
    void navigate({ search: id ? { c: id } : {} });

  // Live updates: the queue, and the open conversation.
  useEffect(() => {
    const refreshQueue = () =>
      void queryClient.invalidateQueries({ queryKey: queueQuery.queryKey });
    const live = openLive({
      onEvent: (event) => {
        refreshQueue();
        if (event.type !== "queue.changed")
          void queryClient.invalidateQueries({
            queryKey: ["agent", "conversation", event.conversation_id],
          });
      },
      onOpen: refreshQueue,
    });
    live.followQueue();
    if (selected) live.follow(selected);
    return () => live.close();
  }, [queryClient, selected]);

  // Notifications while Available: new arrivals and long waits.
  useEffect(() => {
    if (!queue.data) return;
    const waiting = queue.data.waiting;
    if (known.current && available) {
      for (const item of newArrivals(waiting, known.current))
        notify("Someone is waiting for a person", item.person);
    }
    known.current = new Set(waiting.map((item) => item.conversation_id));
  }, [queue.data, available]);
  useEffect(() => {
    if (!queue.data || !available) return;
    for (const item of dueAlerts(
      queue.data.waiting,
      readAt,
      now,
      queue.data.wait_alert_seconds,
      alerted.current,
    )) {
      alerted.current.add(item.conversation_id);
      notify(
        "Still waiting for a person",
        `${item.person} has waited ${waitText(waitedNow(item, readAt, now))}`,
      );
    }
  }, [queue.data, available, now, readAt]);

  async function changeStatus(on: boolean) {
    if (on) await allowNotifications();
    await setStatus(on ? "available" : "away").catch(() => undefined);
    await queryClient.invalidateQueries({ queryKey: queueQuery.queryKey });
  }

  async function leave() {
    setLeaving(true);
    try {
      await signOut(queryClient);
    } finally {
      await navigate({ to: "/login", search: {} });
    }
  }

  return (
    <div className="flex h-dvh flex-col bg-surface text-text">
      <header className="flex items-center gap-3 border-b border-border px-4 py-2">
        <Headset className="size-5 text-muted" aria-hidden="true" />
        <h1 className="font-semibold">Agent console</h1>
        <div className="ml-auto flex items-center gap-3">
          <div className="flex items-center gap-2">
            <Switch
              id="agent-available"
              checked={available}
              disabled={!queue.data}
              onCheckedChange={(on) => void changeStatus(on)}
            />
            <Label htmlFor="agent-available">
              {available ? "Available" : "Away"}
            </Label>
          </div>
          <Button asChild variant="ghost" size="sm">
            <Link to="/chat">Open the chat</Link>
          </Button>
          {me.user.is_admin && (
            <Button asChild variant="ghost" size="sm">
              <Link to="/portal">Portal</Link>
            </Button>
          )}
          <span className="hidden text-small text-muted md:inline">
            {me.user.email}
          </span>
          <Button
            variant="secondary"
            size="sm"
            loading={leaving}
            onClick={leave}
          >
            {leaving ? "Signing out…" : "Sign out"}
          </Button>
        </div>
      </header>
      <div className="flex min-h-0 flex-1">
        <QueueColumn
          queue={queue.data}
          loading={queue.isPending}
          selected={selected}
          readAt={readAt}
          now={now}
          onSelect={select}
        />
        <main className="flex min-w-0 flex-1">
          {selected ? (
            <ConversationPane
              key={selected}
              id={selected}
              onGone={() => select(undefined)}
            />
          ) : (
            <div className="m-auto max-w-md p-6">
              <EmptyState
                title="Pick a conversation"
                description="Conversations handed over by the assistant appear on the left, oldest first. Pick one to see what was said and reply."
              />
            </div>
          )}
        </main>
      </div>
      <Toaster />
    </div>
  );
}

/** The current time, every few seconds (for wait times). */
function useNow(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), TICK_MS);
    return () => clearInterval(timer);
  }, []);
  return now;
}

// --- Queue ---------------------------------------------------------------------------------------

function QueueColumn({
  queue,
  loading,
  selected,
  readAt,
  now,
  onSelect,
}: {
  queue: Queue | undefined;
  loading: boolean;
  selected: string | undefined;
  readAt: number;
  now: number;
  onSelect: (id: string) => void;
}) {
  return (
    <aside
      className="flex w-80 shrink-0 flex-col gap-6 overflow-y-auto border-r border-border bg-surface-sunken p-4"
      aria-label="Conversations"
    >
      <section className="flex flex-col gap-2">
        <h2 className="text-small font-medium text-muted">
          Waiting{queue ? ` (${queue.waiting.length})` : ""}
        </h2>
        {loading && <Skeleton className="h-16 w-full" />}
        {queue?.waiting.length === 0 && (
          <p className="text-small text-muted">Nobody is waiting.</p>
        )}
        <ul className="flex flex-col gap-2" aria-label="Waiting conversations">
          {queue?.waiting.map((item) => {
            const waited = waitedNow(item, readAt, now);
            const long =
              queue.wait_alert_seconds > 0 &&
              waited >= queue.wait_alert_seconds;
            return (
              <li key={item.conversation_id}>
                <button
                  type="button"
                  onClick={() => onSelect(item.conversation_id)}
                  aria-current={
                    selected === item.conversation_id ? "true" : undefined
                  }
                  className={cn(
                    "flex w-full flex-col gap-1 rounded-card border border-border bg-surface-raised p-3 text-left hover:bg-surface-hover",
                    "aria-[current=true]:border-accent",
                    focusRing,
                  )}
                >
                  <span className="font-medium">{item.person}</span>
                  <span className="truncate text-small text-muted">
                    {item.title ?? "New conversation"}
                  </span>
                  <span className="flex flex-wrap items-center gap-2 text-small">
                    <StatusChip tone={long ? "warning" : "neutral"}>
                      Waiting {waitText(waited)}
                    </StatusChip>
                    <span className="text-muted">
                      {REASONS[item.reason ?? ""] ?? "Asked for a person"}
                    </span>
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      </section>
      <section className="flex flex-col gap-2">
        <h2 className="text-small font-medium text-muted">Yours</h2>
        {queue?.mine.length === 0 && (
          <p className="text-small text-muted">
            Conversations you pick appear here.
          </p>
        )}
        <ul className="flex flex-col gap-2" aria-label="Your conversations">
          {queue?.mine.map((item) => (
            <li key={item.conversation_id}>
              <button
                type="button"
                onClick={() => onSelect(item.conversation_id)}
                aria-current={
                  selected === item.conversation_id ? "true" : undefined
                }
                className={cn(
                  "flex w-full flex-col gap-1 rounded-card border border-border bg-surface-raised p-3 text-left hover:bg-surface-hover",
                  "aria-[current=true]:border-accent",
                  focusRing,
                )}
              >
                <span className="font-medium">{item.person}</span>
                <span className="truncate text-small text-muted">
                  {item.title ?? "New conversation"}
                </span>
              </button>
            </li>
          ))}
        </ul>
      </section>
    </aside>
  );
}

// --- One conversation ----------------------------------------------------------------------------

function ConversationPane({ id, onGone }: { id: string; onGone: () => void }) {
  const queryClient = useQueryClient();
  const conversation = useQuery(agentConversationQuery(id));
  const [busy, setBusy] = useState<string | null>(null);

  async function act(name: string, action: () => Promise<unknown>) {
    setBusy(name);
    try {
      await action();
    } catch {
      // The error was shown as a toast.
    } finally {
      setBusy(null);
      await queryClient.invalidateQueries({ queryKey: ["agent"] });
    }
  }

  if (conversation.isPending) {
    return (
      <div className="flex flex-1 flex-col gap-4 p-6" aria-label="Loading">
        <Skeleton className="h-8 w-1/3" />
        <Skeleton className="h-24 w-full" />
      </div>
    );
  }
  if (conversation.isError) {
    return (
      <div className="m-auto max-w-md p-6">
        <EmptyState
          title="This conversation isn't available"
          description="Another agent may have picked it, or it went back to the assistant."
          action={<Button onClick={onGone}>Back to the queue</Button>}
        />
      </div>
    );
  }
  const data = conversation.data;
  return (
    <div className="flex min-w-0 flex-1">
      <section
        className="flex min-w-0 flex-1 flex-col"
        aria-label="Conversation"
      >
        <div className="flex flex-wrap items-center gap-3 border-b border-border px-6 py-3">
          <h2 className="text-heading font-semibold">{data.person}</h2>
          <StateChip conversation={data} />
          <div className="ml-auto flex gap-2">
            {data.state === "waiting_for_agent" && (
              <Button
                loading={busy === "accept"}
                onClick={() => void act("accept", () => accept(id))}
              >
                Pick this conversation
              </Button>
            )}
            {data.mine && data.state === "with_agent" && (
              <Button
                variant="secondary"
                loading={busy === "return"}
                onClick={() =>
                  void act("return", async () => {
                    await giveBack(id);
                    toast.success("The assistant answers this person again.");
                  })
                }
              >
                Return to assistant
              </Button>
            )}
            {data.state !== "closed" && (
              <CloseButton
                busy={busy === "close"}
                onClose={() => void act("close", () => close(id))}
              />
            )}
          </div>
        </div>
        <Transcript conversation={data} />
        {data.mine && data.state === "with_agent" && (
          <ReplyBox
            id={id}
            onSent={() =>
              queryClient.invalidateQueries({ queryKey: ["agent"] })
            }
          />
        )}
      </section>
      <SidePanel conversation={data} />
    </div>
  );
}

function StateChip({ conversation }: { conversation: AgentConversation }) {
  if (conversation.state === "waiting_for_agent")
    return <StatusChip tone="warning">Waiting for a person</StatusChip>;
  if (conversation.state === "with_agent")
    return (
      <StatusChip tone="success">
        {conversation.mine ? "With you" : `With ${conversation.agent_name}`}
      </StatusChip>
    );
  if (conversation.state === "closed")
    return <StatusChip tone="neutral">Closed</StatusChip>;
  return <StatusChip tone="neutral">With the assistant</StatusChip>;
}

function CloseButton({
  busy,
  onClose,
}: {
  busy: boolean;
  onClose: () => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button variant="ghost" loading={busy} onClick={() => setOpen(true)}>
        Close
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Close this conversation?</DialogTitle>
            <DialogDescription>
              The person can't continue it; they can start a new chat. This
              can't be undone.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="secondary" onClick={() => setOpen(false)}>
              Keep it open
            </Button>
            <Button
              variant="danger"
              onClick={() => {
                setOpen(false);
                onClose();
              }}
            >
              Close conversation
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

function Transcript({ conversation }: { conversation: AgentConversation }) {
  const end = useRef<HTMLDivElement>(null);
  const count = conversation.messages.length;
  useEffect(() => {
    if (count) end.current?.scrollIntoView?.({ block: "end" });
  }, [count]);
  return (
    <div className="min-h-0 flex-1 overflow-y-auto px-6 py-4">
      <ol className="flex flex-col gap-4" aria-label="Transcript">
        {conversation.messages.map((message) => {
          const who =
            message.role === "user"
              ? conversation.person
              : message.role === "agent"
                ? (message.author_name ?? "Agent")
                : "Assistant";
          return (
            <li
              key={message.id}
              className={cn(
                "flex max-w-[85%] flex-col gap-1",
                message.role === "user" && "self-end items-end",
              )}
            >
              <span className="flex items-center gap-1.5 text-small font-medium text-muted">
                {message.role === "agent" && (
                  <UserRound className="size-4" aria-hidden="true" />
                )}
                {who}
                {message.low_confidence && (
                  <span className="font-normal">· unsure answer</span>
                )}
                {message.feedback === -1 && (
                  <span className="font-normal">· marked as bad</span>
                )}
              </span>
              <div
                className={cn(
                  "rounded-card border border-border px-4 py-2 whitespace-pre-wrap break-words",
                  message.role === "user" ? "bg-surface-raised" : "bg-surface",
                )}
              >
                {message.text}
              </div>
            </li>
          );
        })}
      </ol>
      <div ref={end} />
    </div>
  );
}

function ReplyBox({ id, onSent }: { id: string; onSent: () => Promise<void> }) {
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [drafting, setDrafting] = useState(false);

  async function send() {
    if (!text.trim()) return;
    setSending(true);
    try {
      await reply(id, text);
      setText("");
      await onSent();
    } catch {
      // The error was shown as a toast; the text stays to try again.
    } finally {
      setSending(false);
    }
  }

  async function draft() {
    setDrafting(true);
    try {
      const suggestion = await suggestReply(id);
      setText(suggestion.text);
      toast.success("Draft ready. Check and edit it before sending.");
    } catch {
      // Shown as a toast.
    } finally {
      setDrafting(false);
    }
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      void send();
    }
  }

  return (
    <div className="flex flex-col gap-2 border-t border-border px-6 py-3">
      <Label htmlFor="agent-reply">Your reply</Label>
      <Textarea
        id="agent-reply"
        value={text}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={onKeyDown}
        rows={3}
        placeholder="Write to the person. Ctrl+Enter sends."
      />
      <div className="flex gap-2">
        <Button
          loading={sending}
          disabled={!text.trim()}
          onClick={() => void send()}
        >
          Reply
        </Button>
        <Button
          variant="secondary"
          loading={drafting}
          onClick={() => void draft()}
        >
          Suggest reply
        </Button>
      </div>
    </div>
  );
}

// --- Summary, sources, notes ---------------------------------------------------------------------

function SidePanel({ conversation }: { conversation: AgentConversation }) {
  const queryClient = useQueryClient();
  const [summary, setSummary] = useState<string | null>(null);
  const [summarising, setSummarising] = useState(false);
  const [notes, setNotes] = useState(conversation.notes);
  const [saving, setSaving] = useState(false);
  const canNote =
    conversation.state === "waiting_for_agent" || conversation.mine;

  async function makeSummary() {
    setSummarising(true);
    try {
      setSummary((await summarise(conversation.id)).text);
    } catch {
      // Shown as a toast.
    } finally {
      setSummarising(false);
    }
  }

  async function keepNotes() {
    setSaving(true);
    try {
      const saved = await saveNotes(conversation.id, notes);
      setNotes(saved.notes);
      toast.success("Notes saved.");
      await queryClient.invalidateQueries({
        queryKey: ["agent", "conversation", conversation.id],
      });
    } catch {
      // Shown as a toast.
    } finally {
      setSaving(false);
    }
  }

  return (
    <section
      className="flex w-80 shrink-0 flex-col gap-6 overflow-y-auto border-l border-border p-4"
      aria-label="About this conversation"
    >
      <section className="flex flex-col gap-2">
        <h3 className="text-small font-medium text-muted">Summary</h3>
        {summary ? (
          <p className="text-small">{summary}</p>
        ) : (
          <p className="text-small text-muted">
            A short summary written by the AI model, for a quick start.
          </p>
        )}
        <Button
          size="sm"
          variant="secondary"
          className="self-start"
          loading={summarising}
          onClick={() => void makeSummary()}
        >
          {summary ? "Summarise again" : "Summarise"}
        </Button>
      </section>
      <section className="flex flex-col gap-2">
        <h3 className="text-small font-medium text-muted">
          Sources the assistant used
        </h3>
        {conversation.sources.length === 0 ? (
          <p className="text-small text-muted">None.</p>
        ) : (
          <ul className="flex flex-col gap-1 text-small">
            {conversation.sources.map((source) => (
              <li key={source.document_id}>
                {source.url ? (
                  <a
                    href={source.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className={cn(
                      "inline-flex items-center gap-1 text-accent-text underline",
                      focusRing,
                    )}
                  >
                    {source.title}
                    <ExternalLink className="size-4" aria-hidden="true" />
                    <span className="sr-only">(opens in a new tab)</span>
                  </a>
                ) : (
                  source.title
                )}
              </li>
            ))}
          </ul>
        )}
      </section>
      <section className="flex flex-col gap-2">
        <Label htmlFor="agent-notes">Notes for agents</Label>
        <Textarea
          id="agent-notes"
          value={notes}
          onChange={(event) => setNotes(event.target.value)}
          rows={5}
          disabled={!canNote}
          placeholder="Only agents see these notes."
        />
        <Button
          size="sm"
          variant="secondary"
          className="self-start"
          loading={saving}
          disabled={!canNote || notes === conversation.notes}
          onClick={() => void keepNotes()}
        >
          Save notes
        </Button>
      </section>
    </section>
  );
}
