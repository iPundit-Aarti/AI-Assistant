/*
 * The chat screen (task 6.1, DESIGN §17.2): the conversation list on the left
 * (collapsible), the thread in the centre (at most 760 px wide), the source panel on the
 * right when a citation is opened. For every signed-in person; admins also get a link
 * to the portal, agents to the agent console (task 10.3). "Talk to a person" asks for
 * a person (task 10.3).
 */
import {
  Button,
  ChatThread,
  type Citation,
  EmptyState,
  Skeleton,
  SourcePanel,
  Toaster,
  type ChatMessage,
  type Handover,
  type HandoverInfo,
  fromSaved,
  useChat,
} from "@lumen/shared";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Link,
  Outlet,
  useNavigate,
  useParams,
  useRouteContext,
} from "@tanstack/react-router";
import { PanelLeftClose, PanelLeftOpen } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { signOut } from "../auth";
import { basePath } from "../basePath";
import { ConversationList } from "./ConversationList";
import { assistantQuery, conversationQuery } from "./queries";

function wideScreen(): boolean {
  return globalThis.matchMedia?.("(min-width: 768px)").matches ?? true;
}

/** The frame: header, conversation list and the open chat. */
export function ChatLayout() {
  const { me } = useRouteContext({ from: "/chat" });
  const { conversationId } = useParams({ strict: false });
  const assistant = useQuery(assistantQuery);
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [listOpen, setListOpen] = useState(wideScreen);
  const [leaving, setLeaving] = useState(false);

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
      <header className="flex items-center gap-2 border-b border-border px-3 py-2">
        <Button
          variant="ghost"
          size="icon"
          aria-label={listOpen ? "Hide conversations" : "Show conversations"}
          aria-expanded={listOpen}
          onClick={() => setListOpen((open) => !open)}
        >
          {listOpen ? (
            <PanelLeftClose aria-hidden="true" />
          ) : (
            <PanelLeftOpen aria-hidden="true" />
          )}
        </Button>
        <p className="font-semibold">
          {assistant.data?.assistant_name ?? "Lumen"}
        </p>
        <div className="ml-auto flex items-center gap-3">
          {me.user.is_agent && (
            <Button asChild variant="ghost" size="sm">
              <Link to="/agent">Agent console</Link>
            </Button>
          )}
          {me.user.is_admin && (
            <Button asChild variant="ghost" size="sm">
              <Link to="/portal">Portal</Link>
            </Button>
          )}
          <Button asChild variant="ghost" size="sm">
            <Link to="/me">My settings</Link>
          </Button>
          <span className="hidden text-small text-muted sm:inline">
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
      <div className="relative flex min-h-0 flex-1">
        {listOpen && (
          <ConversationList
            currentId={conversationId ?? null}
            className="absolute inset-y-0 left-0 z-20 md:static"
          />
        )}
        <main className="flex min-w-0 flex-1">
          <Outlet />
        </main>
      </div>
      <Toaster />
    </div>
  );
}

/** `/chat`: a new conversation, created with the first message or file. */
export function NewChatPage() {
  const { me } = useRouteContext({ from: "/chat" });
  return (
    <ChatScreen
      key="new"
      conversationId={null}
      initial={[]}
      isAdmin={me.user.is_admin}
    />
  );
}

/** `/chat/$conversationId`: one of the person's conversations. */
export function ConversationPage() {
  const { conversationId } = useParams({ from: "/chat/$conversationId" });
  const { me } = useRouteContext({ from: "/chat" });
  const conversation = useQuery(conversationQuery(conversationId));
  if (conversation.isPending) {
    return (
      <div
        className="mx-auto flex w-full max-w-[760px] flex-col gap-6 px-4 py-6"
        aria-label="Loading the conversation"
      >
        <Skeleton className="ml-auto h-10 w-1/2" />
        <Skeleton className="h-24 w-full" />
        <Skeleton className="ml-auto h-10 w-1/3" />
      </div>
    );
  }
  if (conversation.isError) {
    return (
      <div className="flex flex-1 items-center justify-center p-6">
        <EmptyState
          title="This conversation isn't available"
          description="It may have been deleted, or it belongs to someone else."
          action={
            <Button asChild>
              <Link to="/chat">Start a new chat</Link>
            </Button>
          }
        />
      </div>
    );
  }
  return (
    <ChatScreen
      key={conversationId}
      conversationId={conversationId}
      initial={conversation.data.messages.map(fromSaved)}
      handover={{
        state: conversation.data.state,
        agentName: conversation.data.agent_name ?? null,
      }}
      handoverInfo={conversation.data.handover ?? null}
      isAdmin={me.user.is_admin}
    />
  );
}

function ChatScreen({
  conversationId,
  initial,
  handover,
  handoverInfo,
  isAdmin,
}: {
  conversationId: string | null;
  initial: ChatMessage[];
  handover?: Handover;
  handoverInfo?: HandoverInfo | null;
  isAdmin: boolean;
}) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const assistant = useQuery(assistantQuery);
  const [source, setSource] = useState<Citation | null>(null);

  // This screen owns its messages; reopening the conversation reads it again.
  useEffect(
    () => () => {
      if (conversationId)
        queryClient.removeQueries({
          queryKey: ["conversation", conversationId],
        });
    },
    [conversationId, queryClient],
  );

  const onConversation = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ["conversations"] });
  }, [queryClient]);

  const onAnswered = useCallback(
    async (id: string) => {
      await queryClient.invalidateQueries({ queryKey: ["conversations"] });
      if (conversationId === null) {
        // A new chat: move to its own address once the first answer is saved.
        await queryClient.prefetchQuery(conversationQuery(id));
        await navigate({
          to: "/chat/$conversationId",
          params: { conversationId: id },
          replace: true,
        });
      }
    },
    [conversationId, navigate, queryClient],
  );

  const onSourceImportComplete = useCallback(
    async (id: string) => {
      await queryClient.invalidateQueries({ queryKey: ["conversations"] });
      if (conversationId === null) {
        await queryClient.prefetchQuery(conversationQuery(id));
        await navigate({
          to: "/chat/$conversationId",
          params: { conversationId: id },
          replace: true,
        });
      }
    },
    [conversationId, navigate, queryClient],
  );

  const chat = useChat({
    conversationId,
    messages: initial,
    onConversation,
    onAnswered,
    handover,
    handoverInfo,
  });
  const { requestHuman } = chat;
  const onRequestHuman = useCallback(() => void requestHuman(), [requestHuman]);

  return (
    <div className="relative flex min-h-0 min-w-0 flex-1">
      <ChatThread
        chat={chat}
        assistant={assistant.data}
        onOpenCitation={setSource}
        settingsHref={`${basePath()}/me`}
        onRequestHuman={
          assistant.data?.handover_enabled === false
            ? undefined
            : onRequestHuman
        }
        isAdmin={isAdmin}
        onSourceImportComplete={onSourceImportComplete}
        className="min-w-0 flex-1"
      />
      {source && (
        <SourcePanel
          key={source.chunk_id}
          citation={source}
          onClose={() => setSource(null)}
          className="absolute inset-x-0 top-0 bottom-36 z-10 border-b shadow-popover lg:static lg:w-96 lg:shrink-0 lg:border-b-0 lg:border-l lg:shadow-none"
        />
      )}
    </div>
  );
}
