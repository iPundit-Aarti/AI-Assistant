// What the agent console reads and changes (task 10.3, DESIGN §15.3).
import { type Schema, api, call } from "@lumen/shared";
import { queryOptions } from "@tanstack/react-query";

export type Queue = Schema<"AgentQueueOut">;
export type Waiting = Schema<"AgentWaitingOut">;
export type AgentConversation = Schema<"AgentConversationOut">;

export const queueQuery = queryOptions({
  queryKey: ["agent", "queue"],
  queryFn: () => call(api.GET("/api/agent/queue")),
});

export function agentConversationQuery(id: string) {
  return queryOptions({
    queryKey: ["agent", "conversation", id],
    queryFn: () =>
      call(
        api.GET("/api/agent/conversations/{conversation_id}", {
          params: { path: { conversation_id: id } },
        }),
      ),
    retry: false,
  });
}

export function setStatus(status: "available" | "away") {
  return call(api.PUT("/api/agent/status", { body: { status } }));
}

const path = (id: string) => ({ params: { path: { conversation_id: id } } });

export const accept = (id: string) =>
  call(api.POST("/api/agent/conversations/{conversation_id}/accept", path(id)));

export const reply = (id: string, text: string) =>
  call(
    api.POST("/api/agent/conversations/{conversation_id}/reply", {
      ...path(id),
      body: { text },
    }),
  );

export const giveBack = (id: string) =>
  call(api.POST("/api/agent/conversations/{conversation_id}/return", path(id)));

export const close = (id: string) =>
  call(api.POST("/api/agent/conversations/{conversation_id}/close", path(id)));

export const saveNotes = (id: string, notes: string) =>
  call(
    api.PUT("/api/agent/conversations/{conversation_id}/notes", {
      ...path(id),
      body: { notes },
    }),
  );

export const summarise = (id: string) =>
  call(
    api.POST("/api/agent/conversations/{conversation_id}/summary", path(id)),
  );

export const suggestReply = (id: string) =>
  call(
    api.POST("/api/agent/conversations/{conversation_id}/suggest", path(id)),
  );
