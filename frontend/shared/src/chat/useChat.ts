/*
 * One conversation on screen (task 6.1): its messages, sending, regenerating, stopping
 * and feedback. A new chat has no conversation until the first message or file; it is
 * created then and reported through `onConversation`.
 */
import { useCallback, useReducer, useRef, useState } from "react";

import { ApiError } from "../api";
import {
  type PageContext,
  createConversation,
  sendFeedback,
  stopAnswer,
  streamAnswer,
} from "./client";
import type { SseEvent } from "./sse";
import {
  type ChatMessage,
  type ChatState,
  type MessageFile,
  chatReducer,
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
}

export interface ChatController {
  conversationId: string | null;
  state: ChatState;
  /** The conversation, created now if this chat has none yet. */
  ensureConversation: () => Promise<string>;
  send: (text: string, files?: MessageFile[]) => Promise<void>;
  regenerate: () => Promise<void>;
  stop: () => Promise<void>;
  feedback: (messageId: string, value: 1 | -1, note?: string) => Promise<void>;
}

function errorText(error: unknown): string {
  return error instanceof ApiError
    ? error.message
    : "Something went wrong. Please try again.";
}

export function useChat(options: ChatOptions): ChatController {
  const [state, dispatch] = useReducer(chatReducer, {
    messages: options.messages,
    running: false,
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

  const run = useCallback(
    async (id: string, request: Parameters<typeof streamAnswer>[1]) => {
      let ended = false;
      try {
        await streamAnswer(id, request, (event: SseEvent) => {
          if (ENDINGS.has(event.event)) ended = true;
          dispatch({ type: "event", event });
        });
        if (!ended) dispatch({ type: "failed", error: CUT_OFF });
      } catch (error) {
        dispatch({ type: "failed", error: errorText(error) });
      } finally {
        onAnswered?.(id);
      }
    },
    [onAnswered],
  );

  const send = useCallback(
    async (text: string, files: MessageFile[] = []) => {
      const question = { id: localId(), text, files };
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
        fileIds: files.map((file) => file.id),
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

  return {
    conversationId,
    state,
    ensureConversation,
    send,
    regenerate,
    stop,
    feedback,
  };
}
