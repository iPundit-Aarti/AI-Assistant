/*
 * The widget inside the shadow root (task 7.1, DESIGN §16): the same chat as the web
 * app (`@lumen/shared` chat), shown as a bubble, docked panel or inline. Bubble behaviour
 * and positions follow AnythingLLM's embed (vendor/anythingllm-embed).
 *
 * The widget's look (accent colour, window title), greeting, suggested questions and
 * whether "Talk to a person" is offered are set in the portal (task 7.3) and come with
 * `GET /api/assistant` each time the widget loads.
 */
import {
  type Assistant,
  ChatThread,
  type Citation,
  SourcePanel,
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
  accentStyle,
  apiUrl,
  buttonVariants,
  cn,
  getAssistant,
  useChat,
} from "@lumen/shared";
import { SquarePen, X } from "lucide-react";
import { type ReactNode, useCallback, useEffect, useState } from "react";

import type { Bridge } from "./bridge";
import { type SessionStatus, type SignInResult, useSession } from "./session";
import { OpenButton } from "./vendor/anythingllm-embed/OpenButton";
import {
  POSITION_CLASSES,
  type WidgetSettings,
} from "./vendor/anythingllm-embed/settings";
import { useOpen } from "./vendor/anythingllm-embed/useOpen";

export type Emit = (name: string, detail?: unknown) => void;

// Bubble and panel: above the host page's own layers. Set on the root, so tooltips and
// menus (rendered into it) still stack above the chat window.
const ON_TOP = "relative z-[2147483000]";

export function Widget({
  settings,
  bridge,
  emit,
}: {
  settings: WidgetSettings;
  bridge: Bridge;
  emit: Emit;
}) {
  // Floating parts (tooltips, menus, hover cards, dialogs) render here, inside the
  // shadow root, so they are styled (DESIGN §16.3).
  const [container, setContainer] = useState<HTMLDivElement | null>(null);
  const { session, retry } = useSession({
    widgetId: settings.widgetId,
    tokenUrl: settings.tokenUrl,
  });
  const ready = session.status === "ready";
  const inline = settings.mode === "inline";
  const onChange = useCallback(
    (open: boolean) => emit(open ? "lumen-open" : "lumen-close"),
    [emit],
  );
  const { isOpen, setOpen } = useOpen(
    settings.widgetId,
    settings.openOnLoad,
    onChange,
  );
  const open = inline || isOpen;

  useEffect(() => {
    const stopOpen = bridge.handle("open", () => setOpen(true));
    const stopClose = bridge.handle("close", () => setOpen(false));
    return () => {
      stopOpen();
      stopClose();
    };
  }, [bridge, setOpen]);

  const assistant = useAssistant(session.status);
  const name =
    assistant?.look?.title || assistant?.assistant_name || "Assistant";

  return (
    <div
      ref={setContainer}
      className={cn("lumen-root", !inline && ON_TOP)}
      style={accentStyle(assistant?.look?.accent_color)}
    >
      <TooltipProvider>
        <div
          data-lumen="window"
          role={inline ? undefined : "dialog"}
          aria-label={inline ? undefined : name}
          hidden={!open}
          className={cn(
            "flex flex-col overflow-hidden bg-surface text-text",
            inline && "size-full",
            settings.mode === "bubble" &&
              cn(
                "fixed rounded-card border border-border shadow-popover",
                POSITION_CLASSES[settings.position],
              ),
            settings.mode === "panel" &&
              cn(
                "fixed inset-y-0 border-border shadow-popover",
                settings.position.endsWith("left")
                  ? "left-0 border-r"
                  : "right-0 border-l",
              ),
          )}
          style={windowSize(settings)}
        >
          <Header
            name={name}
            container={container}
            onNewChat={ready ? () => bridge.call("new") : null}
            onClose={inline ? null : () => setOpen(false)}
          />
          {ready ? (
            <ChatPane
              bridge={bridge}
              assistant={assistant}
              container={container}
              emit={emit}
            />
          ) : (
            <SessionMessage session={session} onRetry={retry} />
          )}
        </div>
        {!inline && !open && (
          <div
            className={cn("fixed", launcherPlace(settings))}
            data-lumen="launcher"
          >
            <OpenButton
              icon={settings.chatIcon}
              color={settings.buttonColor}
              label={`Open the chat with ${name}`}
              onOpen={() => setOpen(true)}
            />
          </div>
        )}
      </TooltipProvider>
    </div>
  );
}

function windowSize(settings: WidgetSettings) {
  if (settings.mode === "bubble")
    return {
      width: `min(${settings.windowWidth}, calc(100vw - 32px))`,
      height: `min(${settings.windowHeight}, calc(100vh - 32px))`,
    };
  if (settings.mode === "panel")
    return { width: `min(${settings.windowWidth}, 100vw)` };
  return undefined;
}

function launcherPlace(settings: WidgetSettings): string {
  if (settings.mode === "panel")
    return settings.position.endsWith("left")
      ? "bottom-0 left-0 ml-4 mb-4"
      : "bottom-0 right-0 mr-4 mb-4";
  return POSITION_CLASSES[settings.position];
}

function useAssistant(session: SessionStatus): Assistant | null {
  const [assistant, setAssistant] = useState<Assistant | null>(null);
  useEffect(() => {
    if (session !== "ready") return;
    let current = true;
    getAssistant()
      .then((found) => {
        if (current) setAssistant(found);
      })
      .catch(() => undefined); // the chat still works with the default name
    return () => {
      current = false;
    };
  }, [session]);
  return assistant;
}

function IconButton({
  label,
  onClick,
  container,
  children,
}: {
  label: string;
  onClick: () => void;
  container: HTMLElement | null;
  children: ReactNode;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={label}
          onClick={onClick}
          className={cn(buttonVariants({ variant: "ghost", size: "icon" }))}
        >
          {children}
        </button>
      </TooltipTrigger>
      <TooltipContent container={container}>{label}</TooltipContent>
    </Tooltip>
  );
}

function Header({
  name,
  container,
  onNewChat,
  onClose,
}: {
  name: string;
  container: HTMLElement | null;
  onNewChat: (() => void) | null;
  onClose: (() => void) | null;
}) {
  return (
    // A <div>, not <header>: inside the host's page a <header> is a second "banner"
    // landmark next to the host's own (axe landmark-no-duplicate-banner).
    <div
      data-lumen="header"
      className="flex shrink-0 items-center gap-1 border-b border-border bg-surface-raised py-1.5 pr-1.5 pl-4"
    >
      <h2 className="min-w-0 flex-1 truncate text-body font-semibold">
        {name}
      </h2>
      {onNewChat && (
        <IconButton label="New chat" onClick={onNewChat} container={container}>
          <SquarePen aria-hidden="true" />
        </IconButton>
      )}
      {onClose && (
        <IconButton
          label="Close the chat"
          onClick={onClose}
          container={container}
        >
          <X aria-hidden="true" />
        </IconButton>
      )}
    </div>
  );
}

const SESSION_WORDS: Record<SessionStatus, string> = {
  loading: "Loading…",
  ready: "",
  "signed-out": "Sign in to Lumen to ask questions.",
  "host-signed-out": "Sign in to this site to ask questions.",
  refused: "The assistant can't sign you in here.",
  unreachable: "Lumen can't be reached right now.",
};

function SessionMessage({
  session,
  onRetry,
}: {
  session: SignInResult;
  onRetry: () => void;
}) {
  if (session.status === "loading")
    return (
      <p className="m-auto text-small text-muted" role="status">
        {SESSION_WORDS.loading}
      </p>
    );
  // Lumen's own sign-in page only helps on Lumen's own site (no widget-id).
  const signedOut = session.status === "signed-out";
  return (
    <div className="m-auto flex max-w-72 flex-col items-center gap-3 p-6 text-center">
      <p>{session.message ?? SESSION_WORDS[session.status]}</p>
      <div className="flex gap-2">
        {signedOut && (
          <a
            href={apiUrl("/login")}
            target="_blank"
            rel="noopener"
            className={buttonVariants({ variant: "primary" })}
          >
            Sign in
          </a>
        )}
        <button
          type="button"
          onClick={onRetry}
          className={buttonVariants({ variant: "secondary" })}
        >
          Try again
        </button>
      </div>
    </div>
  );
}

/** The chat; "New chat" starts a fresh one (a new key remounts it). */
function ChatPane({
  bridge,
  assistant,
  container,
  emit,
}: {
  bridge: Bridge;
  assistant: Assistant | null;
  container: HTMLElement | null;
  emit: Emit;
}) {
  const [chatKey, setChatKey] = useState(0);
  useEffect(
    () => bridge.handle("new", () => setChatKey((n) => n + 1)),
    [bridge],
  );
  return (
    <ChatSession
      key={chatKey}
      bridge={bridge}
      assistant={assistant}
      container={container}
      emit={emit}
    />
  );
}

function ChatSession({
  bridge,
  assistant,
  container,
  emit,
}: {
  bridge: Bridge;
  assistant: Assistant | null;
  container: HTMLElement | null;
  emit: Emit;
}) {
  const getContext = useCallback(() => bridge.context, [bridge]);
  const chat = useChat({ conversationId: null, messages: [], getContext });
  const [source, setSource] = useState<Citation | null>(null);
  const { send, conversationId, requestHuman } = chat;

  useEffect(
    () =>
      bridge.handle("send", (text) => {
        if (text?.trim()) void send(text);
      }),
    [bridge, send],
  );

  // Ask Lumen for a person (task 10.3), and tell the host page.
  const onRequestHuman = useCallback(() => {
    void requestHuman().then(() => emit("lumen-handover", { conversationId }));
  }, [emit, requestHuman, conversationId]);
  // The portal can switch "Talk to a person" off for this widget (task 7.3).
  const handover = assistant?.handover_enabled !== false;

  return (
    <div className="relative flex min-h-0 flex-1">
      <ChatThread
        chat={chat}
        assistant={assistant}
        onOpenCitation={setSource}
        onRequestHuman={handover ? onRequestHuman : undefined}
        container={container}
        className="min-w-0 flex-1"
      />
      {source && (
        <SourcePanel
          key={source.chunk_id}
          citation={source}
          onClose={() => setSource(null)}
          className="absolute inset-0 z-10"
        />
      )}
    </div>
  );
}
