/*
 * One conversation on screen (task 6.1): its messages, sending, regenerating, editing
 * the last question (pilot request 2026-12-14), stopping and feedback. A new chat has no conversation until the first message or file; it is
 * created then and reported through `onConversation`.
 *
 * Talking to a person (task 10.3): `requestHuman` asks for one. While a person is asked
 * for or answering, the chat follows the conversation's live updates: the agent's
 * replies (with their name) and state changes, until it is back with the assistant.
 *
 * Task 10.4: asking may find nobody who can join (outside business hours, no agent
 * Available); `state.desk` then says why, and `leaveMessage` sends the "leave a message"
 * form to support. `cancelHuman` stops waiting.
 */
import { useCallback, useEffect, useReducer, useRef, useState } from "react";

import { ApiError, type LiveEvent, openLive } from "../api";
import { toast } from "../ui";
import {
  type HandoverAnswer,
  type HandoverInfo,
  type PageContext,
  answerToolCall,
  askForPerson,
  cancelPerson,
  createConversation,
  deleteChatFile,
  getConversation,
  leaveMessage as sendLeftMessage,
  sendFeedback,
  stopAnswer,
  streamAnswer,
} from "./client";
import type { SseEvent } from "./sse";
import {
  BOT,
  type ChatMessage,
  type ChatState,
  type Handover,
  type MessageFile,
  type SearchOffer,
  type SourceActionCard,
  NO_DESK,
  chatReducer,
  fromLive,
  fromSaved,
} from "./state";

const CUT_OFF = "The answer was cut off. Try again.";
const ENDINGS = new Set(["done", "error", "forwarded"]);

let counter = 0;
/** A temporary ID for a message the server hasn't named yet. */
function localId(): string {
  counter += 1;
  return `local-${Date.now()}-${counter}`;
}

export interface ChatOptions {
  conversationId: string | null;
  messages: ChatMessage[];
  /** A new conversation was created for this chat. */
  onConversation?: (id: string) => void;
  /** An answer ended (finished, stopped or failed): titles and lists may have changed. */
  onAnswered?: (id: string) => void;
  /** The host page's hint sent with each question (the widget's `setContext`). */
  getContext?: () => PageContext | null;
  /** Who handles a saved conversation (its state and agent's name, task 10.3). */
  handover?: Handover;
  /** A saved conversation's waiting information (task 10.4). */
  handoverInfo?: HandoverInfo | null;
}

export interface ChatController {
  conversationId: string | null;
  state: ChatState;
  /** The conversation, created now if this chat has none yet. */
  ensureConversation: () => Promise<string>;
  send: (text: string, files?: MessageFile[]) => Promise<void>;
  regenerate: () => Promise<void>;
  /** Give the last question new text and answer it again. */
  edit: (text: string) => Promise<void>;
  stop: () => Promise<void>;
  feedback: (messageId: string, value: 1 | -1, note?: string) => Promise<void>;
  removeFile: (fileId: string) => Promise<void>;
  /** Allow (`true`) or cancel (`false`) a tool call waiting for the person. */
  answerTool: (callId: string, allow: boolean) => Promise<void>;
  /** Ask for a person (task 10.3). */
  requestHuman: () => Promise<void>;
  /** Stop waiting for a person (task 10.4). */
  cancelHuman: () => Promise<void>;
  /** Send the "leave a message" form to support (task 10.4); throws if it wasn't sent. */
  leaveMessage: (email: string, message: string) => Promise<void>;
  updateSourceAction: (card: SourceActionCard) => void;
  /** Show (an offer) or close (null) the "Search a website" card. */
  setSearchOffer: (offer: SearchOffer | null) => void;
}

function errorText(error: unknown): string {
  return error instanceof ApiError
    ? error.message
    : "Something went wrong. Please try again.";
}

/** The reducer action for an answer about talking to a person. */
function deskAction(answer: HandoverAnswer, sentTo: string | null) {
  return {
    type: "desk" as const,
    state: answer.state,
    info: answer.info,
    nobody: answer.nobody_available ?? null,
    sentTo,
  };
}

export function useChat(options: ChatOptions): ChatController {
  const [state, dispatch] = useReducer(chatReducer, {
    messages: options.messages,
    running: false,
    handover: options.handover ?? BOT,
    desk: { ...NO_DESK, info: options.handoverInfo ?? null },
  });
  const [conversationId, setConversationId] = useState(options.conversationId);
  const idRef = useRef(options.conversationId);
  const creating = useRef<Promise<string> | null>(null);
  const { onConversation, onAnswered, getContext } = options;

  const ensureConversation = useCallback(async (): Promise<string> => {
    if (idRef.current) return idRef.current;
    creating.current ??= createConversation().then((created) => {
      idRef.current = created.id;
      setConversationId(created.id);
      onConversation?.(created.id);
      return created.id;
    });
    try {
      return await creating.current;
    } finally {
      creating.current = null;
    }
  }, [onConversation]);

  /** Stream one answer; returns the error that stopped it before it started, if any. */
  const run = useCallback(
    async (
      id: string,
      request: Parameters<typeof streamAnswer>[1],
    ): Promise<unknown> => {
      let ended = false;
      try {
        await streamAnswer(id, request, (event: SseEvent) => {
          if (ENDINGS.has(event.event)) ended = true;
          dispatch({ type: "event", event });
        });
        if (!ended) dispatch({ type: "failed", error: CUT_OFF });
        return null;
      } catch (error) {
        dispatch({ type: "failed", error: errorText(error) });
        return error;
      } finally {
        onAnswered?.(id);
      }
    },
    [onAnswered],
  );

  const send = useCallback(
    async (text: string, files: MessageFile[] = []) => {
      const question = { id: localId(), text, files };
      if (files.length > 0 && files.every((file) => file.status === "failed")) {
        dispatch({ type: "attachment-failures", question });
        return;
      }
      let id: string;
      try {
        id = await ensureConversation();
      } catch (error) {
        dispatch({ type: "asked", question, pendingId: localId() });
        dispatch({ type: "failed", error: errorText(error) });
        return;
      }
      dispatch({ type: "asked", question, pendingId: localId() });
      await run(id, {
        text,
        fileIds: files
          .filter((file) => file.status !== "failed" && file.id)
          .map((file) => file.id),
        context: getContext?.() ?? null,
      });
    },
    [ensureConversation, run, getContext],
  );

  const regenerate = useCallback(async () => {
    const id = idRef.current;
    if (!id) return;
    dispatch({ type: "regenerating", pendingId: localId() });
    await run(id, "regenerate");
  }, [run]);

  const edit = useCallback(
    async (text: string) => {
      const id = idRef.current;
      if (!id) return;
      dispatch({ type: "editing", text, pendingId: localId() });
      const error = await run(id, { edit: text });
      // Refused (a person joined, or the text was not accepted): nothing was changed
      // on the server, so show the conversation as it is saved.
      if (
        error instanceof ApiError &&
        error.status >= 400 &&
        error.status < 500
      ) {
        toast.error(error.message);
        await getConversation(id)
          .then((detail) =>
            dispatch({
              type: "loaded",
              messages: detail.messages.map(fromSaved),
            }),
          )
          .catch(() => undefined);
      }
    },
    [run],
  );

  const stop = useCallback(async () => {
    if (idRef.current) await stopAnswer(idRef.current).catch(() => undefined);
  }, []);

  const feedback = useCallback(
    async (messageId: string, value: 1 | -1, note?: string) => {
      await sendFeedback(messageId, value, note);
      dispatch({ type: "feedback", messageId, value });
    },
    [],
  );

  const removeFile = useCallback(async (fileId: string) => {
    const id = idRef.current;
    if (!id) return;
    await deleteChatFile(id, fileId);
    dispatch({ type: "remove-file", fileId });
  }, []);

  const answerTool = useCallback(async (callId: string, allow: boolean) => {
    try {
      await answerToolCall(callId, allow);
    } catch (error) {
      if (!(error instanceof ApiError && error.status === 404)) {
        toast.error(errorText(error));
        return;
      }
      toast.error("This step isn't waiting any more.");
    }
    dispatch({ type: "toolAnswered", callId });
  }, []);

  const requestHuman = useCallback(async () => {
    let id: string;
    try {
      id = await ensureConversation();
    } catch {
      return; // the error was shown as a toast
    }
    const answer = await askForPerson(id).catch(() => null);
    if (answer) dispatch(deskAction(answer, null));
  }, [ensureConversation]);

  const cancelHuman = useCallback(async () => {
    const id = idRef.current;
    if (!id) return;
    const answer = await cancelPerson(id).catch(() => null);
    if (answer) dispatch(deskAction(answer, null));
  }, []);

  const leaveMessage = useCallback(
    async (email: string, message: string) => {
      const id = await ensureConversation();
      const answer = await sendLeftMessage(id, email, message);
      dispatch(deskAction(answer, email));
    },
    [ensureConversation],
  );

  const updateSourceAction = useCallback((card: SourceActionCard) => {
    dispatch({ type: "source-action", card });
  }, []);

  const setSearchOffer = useCallback((offer: SearchOffer | null) => {
    dispatch({ type: "search-offer", offer });
  }, []);

  // Follow live updates while a person is asked for or answering.
  const following =
    conversationId !== null &&
    (state.handover.state === "waiting_for_agent" ||
      state.handover.state === "with_agent");
  useEffect(() => {
    if (!following || !conversationId) return;
    const onEvent = (event: LiveEvent) => {
      if (event.type === "queue.changed") return;
      if (event.conversation_id !== conversationId) return;
      if (event.type === "message.new") {
        dispatch({ type: "incoming", message: fromLive(event.message) });
      } else {
        dispatch({
          type: "handover",
          state: event.state,
          agentName: event.agent_name ?? null,
        });
      }
    };
    // Each time the socket opens, read what may have changed before it was listening.
    const onOpen = () => {
      void getConversation(conversationId)
        .then((detail) => {
          for (const saved of detail.messages)
            dispatch({ type: "incoming", message: fromSaved(saved) });
          dispatch({
            type: "handover",
            state: detail.state,
            agentName: detail.agent_name ?? null,
          });
          if (detail.handover)
            dispatch({ type: "desk", info: detail.handover });
        })
        .catch(() => undefined);
    };
    const live = openLive({ onEvent, onOpen });
    live.follow(conversationId);
    return () => live.close();
  }, [following, conversationId]);

  return {
    conversationId,
    state,
    requestHuman,
    cancelHuman,
    leaveMessage,
    updateSourceAction,
    setSearchOffer,
    ensureConversation,
    send,
    regenerate,
    edit,
    stop,
    feedback,
    removeFile,
    answerTool,
  };
}
