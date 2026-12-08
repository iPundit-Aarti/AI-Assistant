/*
 * Live updates from Lumen (`GET /api/live`, DESIGN §15.4; browser side added in task
 * 10.3): one WebSocket per page. On Lumen's own pages the session cookie signs it in; in
 * the widget (another site) the first request is `{"type": "auth", "token": …}` with the
 * widget session (never in the URL). Requests: subscribe to a conversation or (agents) to
 * the queue. Events: `message.new`, `conversation.state`, `queue.changed`.
 *
 * The socket reconnects by itself (1 s, 2 s, 4 s … up to 30 s) and subscribes again;
 * `onOpen` lets the page reload what it may have missed while it was away.
 */
import { apiUrl, getBearerToken } from "./client";

export interface LiveMessage {
  id: string;
  role: string;
  text: string;
  author_name?: string | null;
  citations?: unknown[];
  created_at?: string;
}

export type LiveEvent =
  | { type: "message.new"; conversation_id: string; message: LiveMessage }
  | {
      type: "conversation.state";
      conversation_id: string;
      state: string;
      agent_name?: string | null;
    }
  | { type: "queue.changed" };

export interface LiveOptions {
  onEvent: (event: LiveEvent) => void;
  /** Called each time the socket (re)opens, after following again: reload what may
   *  have changed while it was closed. */
  onOpen?: () => void;
}

export interface LiveConnection {
  follow: (conversationId: string) => void;
  unfollow: (conversationId: string) => void;
  followQueue: () => void;
  close: () => void;
}

const MAX_DELAY_MS = 30_000;
const EVENTS = new Set(["message.new", "conversation.state", "queue.changed"]);

/** The WebSocket address of `/api/live` (Lumen's own address in the widget). */
export function liveUrl(): string {
  return apiUrl("/api/live").replace(/^http/, "ws");
}

/** Open live updates; follow conversations or the queue on the returned connection. */
export function openLive(options: LiveOptions): LiveConnection {
  const conversations = new Set<string>();
  let queue = false;
  let socket: WebSocket | null = null;
  let closed = false;
  let attempts = 0;
  let timer: ReturnType<typeof setTimeout> | null = null;

  function send(request: Record<string, unknown>) {
    if (socket?.readyState === WebSocket.OPEN)
      socket.send(JSON.stringify(request));
  }

  function connect() {
    const opened = new WebSocket(liveUrl());
    socket = opened;
    opened.onopen = () => {
      const token = getBearerToken();
      if (token) send({ type: "auth", token });
      for (const id of conversations)
        send({ type: "subscribe", conversation_id: id });
      if (queue) send({ type: "subscribe", queue: true });
      attempts = 0;
      options.onOpen?.();
    };
    opened.onmessage = (message) => {
      let data: unknown;
      try {
        data = JSON.parse(String(message.data));
      } catch {
        return;
      }
      const type = (data as { type?: unknown } | null)?.type;
      if (typeof type === "string" && EVENTS.has(type))
        options.onEvent(data as LiveEvent);
    };
    opened.onclose = () => {
      if (closed || socket !== opened) return;
      attempts += 1;
      const delay = Math.min(1000 * 2 ** (attempts - 1), MAX_DELAY_MS);
      timer = setTimeout(connect, delay);
    };
  }

  connect();
  return {
    follow(id) {
      if (conversations.has(id)) return;
      conversations.add(id);
      send({ type: "subscribe", conversation_id: id });
    },
    unfollow(id) {
      if (!conversations.delete(id)) return;
      send({ type: "unsubscribe", conversation_id: id });
    },
    followQueue() {
      queue = true;
      send({ type: "subscribe", queue: true });
    },
    close() {
      closed = true;
      if (timer) clearTimeout(timer);
      socket?.close();
    },
  };
}
