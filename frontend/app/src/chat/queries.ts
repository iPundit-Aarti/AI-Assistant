// What the chat screen reads from the API (task 6.1).
import {
  getAssistant,
  getConversation,
  listConversations,
} from "@lumen/shared";
import { queryOptions } from "@tanstack/react-query";

export const conversationsQuery = queryOptions({
  queryKey: ["conversations"],
  queryFn: listConversations,
});

/** One conversation with its messages. Kept briefly: the open chat owns its messages,
 * and the screen removes this when it closes, so reopening reads it again. */
export function conversationQuery(id: string) {
  return queryOptions({
    queryKey: ["conversation", id],
    queryFn: () => getConversation(id),
    staleTime: 30_000,
    retry: false,
  });
}

export const assistantQuery = queryOptions({
  queryKey: ["assistant"],
  queryFn: getAssistant,
  staleTime: 5 * 60_000,
});
