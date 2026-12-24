/*
 * The messages of one conversation and how the answer stream changes them (task 6.1).
 * A plain reducer, so the chat screen and the widget (task 7.1) share the same rules.
 * Only one answer is written at a time: stream events apply to the last message.
 */
import type { Schema } from "../api";
import type { SseEvent } from "./sse";

type HandoverInfo = Schema<"HandoverInfo">;
export type SourceActionCard = Schema<"SourceActionCard">;

/** A cited source, as the `citations` event and saved answers carry it. */
export interface Citation {
  n: number;
  chunk_id: string;
  document_id: string;
  title: string;
  url?: string | null;
  origin?: string;
  snippet?: string; // only in the stream, for the hover card before the preview loads
}

export interface MessageFile {
  id: string;
  name: string;
  mime: string;
  size: number;
  status?: "reading" | "ready" | "failed";
  error?: string;
}

/** A tool waiting for the person's Allow or Cancel (task 8.1, `confirm_tool`). */
export interface ToolConfirmation {
  call_id: string;
  name: string;
  args: Record<string, unknown>;
}

export interface ChatMessage {
  id: string;
  /** `agent`: a person from support answered (task 10.3). */
  role: "user" | "assistant" | "agent";
  text: string;
  /** An agent's message: the agent's name. */
  authorName: string | null;
  citations: Citation[];
  files: MessageFile[];
  feedback: number | null;
  lowConfidence: boolean;
  status: "streaming" | "done" | "stopped" | "error";
  /** What is happening before the words arrive ("Searching 3 sources"). */
  statusText: string | null;
  error: string | null;
  confirmTool: ToolConfirmation | null;
  /** Why a person is offered (placeholder until task 10.2). */
  offerHuman: string | null;
  sourceAction: SourceActionCard | null;
  /** "Search a website too?" after this answer (pilot 2026-12-24); not saved. */
  searchOffer: SearchOffer | null;
}

/** The `search_elsewhere` event: a card tied to this person and conversation. */
export interface SearchOffer {
  offer_id: string;
  prominent: boolean;
  query: string;
  warning: string | null;
  sources: { id: string; name: string; description: string }[];
  /** Typed "yes" / "search on <site>": open past the question, at this site if set. */
  open?: boolean;
  sourceId?: string | null;
}

/** Who handles the conversation (task 10.3): the assistant (`bot`), nobody yet
 *  (`waiting_for_agent`), a person (`with_agent`, with their name) or nobody (`closed`). */
export interface Handover {
  state: string;
  agentName: string | null;
}

/** Task 10.4: what the chat shows around talking to a person. */
export interface Desk {
  /** Waiting information and whether the "leave a message" form can send (from the API). */
  info: HandoverInfo | null;
  /** Asking found nobody who can join now: `outside_hours` or `no_agent`. */
  nobody: string | null;
  /** A message for support was sent; answers go to this address. */
  sentTo: string | null;
}

export interface ChatState {
  messages: ChatMessage[];
  running: boolean;
  handover: Handover;
  desk: Desk;
}

export type ChatAction =
  | { type: "loaded"; messages: ChatMessage[] }
  | {
      type: "asked";
      question: { id: string; text: string; files: MessageFile[] };
      pendingId: string;
    }
  | {
      type: "attachment-failures";
      question: { id: string; text: string; files: MessageFile[] };
    }
  | { type: "remove-file"; fileId: string }
  | { type: "regenerating"; pendingId: string }
  | { type: "editing"; text: string; pendingId: string }
  | { type: "event"; event: SseEvent }
  | { type: "failed"; error: string }
  | { type: "feedback"; messageId: string; value: number }
  /** The person allowed or cancelled a tool call, or it no longer waits. */
  | { type: "toolAnswered"; callId: string }
  | { type: "handover"; state: string; agentName?: string | null }
  | {
      type: "desk";
      state?: string;
      info?: HandoverInfo | null;
      nobody?: string | null;
      sentTo?: string | null;
    }
  | { type: "incoming"; message: ChatMessage }
  | { type: "source-action"; card: SourceActionCard }
  /** Show (an offer) or close (null) the "Search a website" card on the last answer. */
  | { type: "search-offer"; offer: SearchOffer | null };

export const BOT: Handover = { state: "bot", agentName: null };
export const NO_DESK: Desk = { info: null, nobody: null, sentTo: null };
export const emptyChat: ChatState = {
  messages: [],
  running: false,
  handover: BOT,
  desk: NO_DESK,
};

function message(
  fields: Pick<ChatMessage, "id" | "role"> & Partial<ChatMessage>,
): ChatMessage {
  return {
    text: "",
    authorName: null,
    citations: [],
    files: [],
    feedback: null,
    lowConfidence: false,
    status: "done",
    statusText: null,
    error: null,
    confirmTool: null,
    offerHuman: null,
    sourceAction: null,
    searchOffer: null,
    ...fields,
  };
}

function roleOf(role: string): ChatMessage["role"] {
  return role === "user" || role === "agent" ? role : "assistant";
}

/** A message saved on the server, as the chat shows it. */
export function fromSaved(saved: Schema<"MessageOut">): ChatMessage {
  return message({
    id: saved.id,
    role: roleOf(saved.role),
    text: saved.text,
    authorName: saved.author_name ?? null,
    citations: saved.citations as unknown as Citation[],
    files: (saved.attachments ?? []).map((file) => ({
      id: String(file.file_id ?? ""),
      name: String(file.name ?? "file"),
      mime: String(file.mime ?? ""),
      size: Number(file.size ?? 0),
      status: "ready",
    })),
    feedback: saved.feedback ?? null,
    lowConfidence: saved.low_confidence ?? false,
    sourceAction: saved.source_action ?? null,
  });
}

/** A message that arrived through live updates (an agent's reply, task 10.3). */
export function fromLive(live: {
  id: string;
  role: string;
  text: string;
  author_name?: string | null;
}): ChatMessage {
  return message({
    id: live.id,
    role: roleOf(live.role),
    text: live.text,
    authorName: live.author_name ?? null,
  });
}

/** Apply `change` to the answer being written (the last message, if it is one). */
function updateAnswer(
  state: ChatState,
  change: (answer: ChatMessage) => ChatMessage | null,
  running = state.running,
): ChatState {
  const last = state.messages.at(-1);
  if (!last || last.role !== "assistant" || last.status !== "streaming") {
    return { ...state, running };
  }
  const changed = change(last);
  const messages = state.messages.slice(0, -1);
  return {
    ...state,
    messages: changed ? [...messages, changed] : messages,
    running,
  };
}

function record(data: unknown): Record<string, unknown> {
  return typeof data === "object" && data !== null && !Array.isArray(data)
    ? (data as Record<string, unknown>)
    : {};
}

/** Put the card on the last answer (finished or not), or close it with null. */
function withSearchOffer(
  state: ChatState,
  offer: SearchOffer | null,
): ChatState {
  let index = -1;
  for (let i = state.messages.length - 1; i >= 0; i -= 1)
    if (state.messages[i]?.role === "assistant") {
      index = i;
      break;
    }
  if (index < 0) {
    if (!offer) return state;
    const id = `search-${offer.offer_id}`;
    return {
      ...state,
      messages: [
        ...state.messages,
        message({ id, role: "assistant", searchOffer: offer }),
      ],
    };
  }
  const messages = state.messages.map((m, i) =>
    i === index ? { ...m, searchOffer: offer } : m,
  );
  return { ...state, messages };
}

function applyEvent(state: ChatState, { event, data }: SseEvent): ChatState {
  const fields = record(data);
  switch (event) {
    case "start":
      return updateAnswer(state, (a) => ({
        ...a,
        id: String(fields.message_id ?? a.id),
      }));
    case "status":
      return updateAnswer(state, (a) => ({
        ...a,
        statusText: String(fields.text ?? ""),
      }));
    case "token":
      return updateAnswer(state, (a) => ({
        ...a,
        text: a.text + String(fields.text ?? ""),
        statusText: null,
      }));
    case "tool": {
      // Running or cancelled: the call no longer waits for the person (task 8.1).
      const name = String(fields.name);
      const statusText =
        fields.state === "running"
          ? `Looking things up (${name})`
          : fields.state === "cancelled"
            ? `Cancelled: ${name} didn't run`
            : null;
      return updateAnswer(state, (a) => ({
        ...a,
        statusText,
        confirmTool: fields.state === "done" ? a.confirmTool : null,
      }));
    }
    case "citations":
      return updateAnswer(state, (a) => ({
        ...a,
        citations: Array.isArray(data) ? (data as Citation[]) : [],
      }));
    case "confirm_tool":
      return updateAnswer(state, (a) => ({
        ...a,
        confirmTool: {
          call_id: String(fields.call_id ?? ""),
          name: String(fields.name ?? ""),
          args: record(fields.args),
        },
      }));
    case "offer_human":
      return updateAnswer(state, (a) => ({
        ...a,
        offerHuman: String(fields.reason ?? "asked"),
      }));
    case "forwarded":
      return updateAnswer(state, () => null, false);
    case "handover": // a person was asked for (auto rule or request_human, task 10.2)
      return {
        ...state,
        handover: { state: "waiting_for_agent", agentName: null },
      };
    case "done":
      return updateAnswer(
        state,
        (a) => ({
          ...a,
          id: String(fields.message_id ?? a.id),
          text: typeof fields.text === "string" ? fields.text : a.text,
          lowConfidence: fields.low_confidence === true,
          status: fields.stopped === true ? "stopped" : "done",
          statusText: null,
          confirmTool: null,
        }),
        false,
      );
    case "search_elsewhere": // comes after `done`: the answer is never delayed
      return withSearchOffer(state, {
        offer_id: String(fields.offer_id ?? ""),
        prominent: fields.prominent === true,
        query: String(fields.query ?? ""),
        warning: typeof fields.warning === "string" ? fields.warning : null,
        sources: Array.isArray(fields.sources)
          ? (fields.sources as SearchOffer["sources"])
          : [],
      });
    case "error":
      return updateAnswer(
        state,
        (a) => ({
          ...a,
          status: "error",
          statusText: null,
          confirmTool: null,
          error: String(
            fields.text ?? "Something went wrong. Please try again.",
          ),
        }),
        false,
      );
    default:
      return state;
  }
}

/** Where the person's last question is, or -1. */
export function lastQuestionIndex(messages: ChatMessage[]): number {
  for (let i = messages.length - 1; i >= 0; i -= 1)
    if (messages[i]?.role === "user") return i;
  return -1;
}

export function chatReducer(state: ChatState, action: ChatAction): ChatState {
  switch (action.type) {
    case "loaded":
      return { ...state, messages: action.messages, running: false };
    case "asked":
      return {
        ...state,
        running: true,
        messages: [
          ...state.messages,
          message({
            id: action.question.id,
            role: "user",
            text: action.question.text,
            files: action.question.files,
          }),
          message({
            id: action.pendingId,
            role: "assistant",
            status: "streaming",
          }),
        ],
      };
    case "attachment-failures":
      return {
        ...state,
        messages: [
          ...state.messages,
          message({
            id: action.question.id,
            role: "user",
            text: action.question.text,
            files: action.question.files,
          }),
        ],
      };
    case "remove-file":
      return {
        ...state,
        messages: state.messages.map((item) => ({
          ...item,
          files: item.files.filter((file) => file.id !== action.fileId),
        })),
      };
    case "regenerating": {
      const last = state.messages.at(-1);
      const kept =
        last?.role === "assistant"
          ? state.messages.slice(0, -1)
          : state.messages;
      return {
        ...state,
        running: true,
        messages: [
          ...kept,
          message({
            id: action.pendingId,
            role: "assistant",
            status: "streaming",
          }),
        ],
      };
    }
    case "editing": {
      // The last question gets its new text; what came after it (its answer) goes.
      const at = lastQuestionIndex(state.messages);
      const question = state.messages[at];
      if (!question) return state;
      return {
        ...state,
        running: true,
        messages: [
          ...state.messages.slice(0, at),
          { ...question, text: action.text },
          message({
            id: action.pendingId,
            role: "assistant",
            status: "streaming",
          }),
        ],
      };
    }
    case "event":
      return applyEvent(state, action.event);
    case "failed":
      return updateAnswer(
        state,
        (a) => ({
          ...a,
          status: "error",
          statusText: null,
          confirmTool: null,
          error: action.error,
        }),
        false,
      );
    case "feedback":
      return {
        ...state,
        messages: state.messages.map((m) =>
          m.id === action.messageId ? { ...m, feedback: action.value } : m,
        ),
      };
    case "toolAnswered":
      return updateAnswer(state, (a) =>
        a.confirmTool?.call_id === action.callId
          ? { ...a, confirmTool: null }
          : a,
      );
    case "handover":
      return {
        ...state,
        handover: {
          state: action.state,
          agentName:
            action.state === "with_agent"
              ? (action.agentName ?? state.handover.agentName)
              : null,
        },
        // A new state: "nobody available" and "message sent" no longer apply.
        desk:
          action.state === state.handover.state
            ? state.desk
            : { ...state.desk, nobody: null, sentTo: null },
      };
    case "desk": {
      const changed =
        action.state !== undefined && action.state !== state.handover.state;
      return {
        ...state,
        handover: changed
          ? { state: action.state ?? state.handover.state, agentName: null }
          : state.handover,
        desk: {
          info: action.info === undefined ? state.desk.info : action.info,
          nobody:
            action.nobody === undefined ? state.desk.nobody : action.nobody,
          sentTo:
            action.sentTo === undefined ? state.desk.sentTo : action.sentTo,
        },
      };
    }
    case "incoming": {
      // Only an agent's replies: the person's own messages and the assistant's answers
      // come through the answer stream.
      const known = state.messages.some((m) => m.id === action.message.id);
      if (known || action.message.role !== "agent") return state;
      const last = state.messages.at(-1);
      const messages =
        last?.status === "streaming"
          ? [...state.messages.slice(0, -1), action.message, last]
          : [...state.messages, action.message];
      return {
        ...state,
        messages,
        handover: {
          state: "with_agent",
          agentName: action.message.authorName ?? state.handover.agentName,
        },
      };
    }
    case "search-offer":
      return withSearchOffer(state, action.offer);
    case "source-action": {
      const id = action.card.action_id;
      const exists = state.messages.some((m) => m.id === id);
      const messages = exists
        ? state.messages.map((m) =>
            m.id === id ? { ...m, sourceAction: action.card } : m,
          )
        : [
            ...state.messages,
            message({
              id,
              role: "assistant",
              sourceAction: action.card,
            }),
          ];
      return { ...state, messages };
    }
  }
}
