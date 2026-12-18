/*
 * The chat's calls to Lumen's API (DESIGN §18). JSON calls go through the generated
 * client (`api`, `call`); the answer stream and file uploads use fetch directly (a
 * streamed body and multipart form), signed in like `api` (the CSRF token, or the
 * widget's bearer token and Lumen's address, task 7.2).
 */
import { ApiError, type Schema, api, apiUrl, authHeaders, call } from "../api";
import { type SseEvent, readStream } from "./sse";

export type Conversation = Schema<"ConversationOut">;
export type ConversationDetail = Schema<"ConversationDetail">;
export type CitationPreview = Schema<"CitationOut">;
export type ChatFile = Schema<"ChatFileOut">;
export type Assistant = Schema<"AssistantOut">;
export type HandoverInfo = Schema<"HandoverInfo">;
export type HandoverAnswer = Schema<"HandoverOut">;

const UNREACHABLE =
  "Lumen can't be reached. Check your connection, then try again.";

export function listConversations(): Promise<Conversation[]> {
  return call(api.GET("/api/conversations"));
}

export function getConversation(id: string): Promise<ConversationDetail> {
  return call(
    api.GET("/api/conversations/{conversation_id}", {
      params: { path: { conversation_id: id } },
    }),
  );
}

export function createConversation(): Promise<Conversation> {
  return call(api.POST("/api/conversations", { body: { remember: true } }));
}

export function renameConversation(
  id: string,
  title: string,
): Promise<Conversation> {
  return call(
    api.PATCH("/api/conversations/{conversation_id}", {
      params: { path: { conversation_id: id } },
      body: { title },
    }),
  );
}

export function deleteConversation(id: string): Promise<unknown> {
  return call(
    api.DELETE("/api/conversations/{conversation_id}", {
      params: { path: { conversation_id: id } },
    }),
  );
}

/** Ask for a person (task 10.2). Task 10.4: `nobody_available` when nobody can join now
 *  (the state stays `bot`), with the waiting information and the form's set-up. */
export function askForPerson(id: string): Promise<HandoverAnswer> {
  return call(
    api.POST("/api/conversations/{conversation_id}/handover", {
      params: { path: { conversation_id: id } },
    }),
  );
}

/** Stop waiting for a person (task 10.4). */
export function cancelPerson(id: string): Promise<HandoverAnswer> {
  return call(
    api.POST("/api/conversations/{conversation_id}/handover/cancel", {
      params: { path: { conversation_id: id } },
    }),
  );
}

/** The "leave a message" form (task 10.4): support answers by email. */
export function leaveMessage(
  id: string,
  email: string,
  message: string,
): Promise<HandoverAnswer> {
  return call(
    api.POST("/api/conversations/{conversation_id}/handover/message", {
      params: { path: { conversation_id: id } },
      body: { email, message },
    }),
  );
}

export function stopAnswer(id: string): Promise<unknown> {
  return call(
    api.POST("/api/conversations/{conversation_id}/stop", {
      params: { path: { conversation_id: id } },
    }),
  );
}

/** Allow (`true`) or cancel (`false`) a tool call waiting for the person (task 8.1). */
export function answerToolCall(
  callId: string,
  allow: boolean,
): Promise<unknown> {
  return call(
    api.POST("/api/tools/confirm/{call_id}", {
      params: { path: { call_id: callId } },
      body: { allow },
    }),
  );
}

export function sendFeedback(
  messageId: string,
  value: 1 | -1,
  note?: string,
): Promise<unknown> {
  return call(
    api.POST("/api/messages/{message_id}/feedback", {
      params: { path: { message_id: messageId } },
      body: { value, note: note || null },
    }),
  );
}

export function getCitation(chunkId: string): Promise<CitationPreview> {
  return call(
    api.GET("/api/citations/{chunk_id}", {
      params: { path: { chunk_id: chunkId } },
    }),
  );
}

export function getAssistant(): Promise<Assistant> {
  return call(api.GET("/api/assistant"));
}

/**
 * What the host page says the person is looking at (the widget's `setContext`, task
 * 7.1). It only helps the search find the right documents; it never grants access.
 */
export interface PageContext {
  page?: string | null;
  recordId?: string | null;
}

function messageBody(request: {
  text: string;
  fileIds: string[];
  context?: PageContext | null;
}): Record<string, unknown> {
  const body: Record<string, unknown> = {
    text: request.text,
    file_ids: request.fileIds,
  };
  const page = request.context?.page || null;
  const recordId = request.context?.recordId || null;
  if (page || recordId) body.context = { page, record_id: recordId };
  return body;
}

function headers(json: boolean): HeadersInit {
  return {
    ...(json ? { "Content-Type": "application/json" } : {}),
    ...authHeaders(),
  };
}

async function failure(response: Response): Promise<ApiError> {
  const body = (await response.json().catch(() => ({}))) as Partial<{
    code: string;
    message: string;
  }>;
  return new ApiError(
    response.status,
    body.code ?? "http_error",
    body.message ?? `The request failed (${response.status}).`,
  );
}

/** Upload a file or image to the conversation; attach it to a message by its ID. */
export async function uploadChatFile(
  conversationId: string,
  file: File,
  signal?: AbortSignal,
): Promise<ChatFile> {
  const form = new FormData();
  form.append("file", file, file.name);
  let response: Response;
  try {
    response = await fetch(
      apiUrl(`/api/conversations/${conversationId}/files`),
      {
        method: "POST",
        body: form,
        headers: headers(false),
        credentials: "same-origin",
        signal,
      },
    );
  } catch {
    throw new ApiError(0, "unreachable", UNREACHABLE);
  }
  if (!response.ok) throw await failure(response);
  return (await response.json()) as ChatFile;
}

/** What `streamAnswer` asks for: a new message, the last answer again, or the last
 * question edited (`edit` = its new text) and answered again. */
export type AnswerRequest =
  | { text: string; fileIds: string[]; context?: PageContext | null }
  | "regenerate"
  | { edit: string };

function answerCall(request: AnswerRequest): { path: string; body?: string } {
  if (request === "regenerate") return { path: "regenerate" };
  if ("edit" in request)
    return { path: "edit", body: JSON.stringify({ text: request.edit }) };
  return { path: "messages", body: JSON.stringify(messageBody(request)) };
}

/**
 * Send a message (or regenerate the last answer, or edit the last question) and pass
 * each stream event to `onEvent` until the answer ends. Errors before the stream
 * starts become an ApiError.
 */
export async function streamAnswer(
  conversationId: string,
  request: AnswerRequest,
  onEvent: (event: SseEvent) => void,
): Promise<void> {
  const { path, body } = answerCall(request);
  let response: Response;
  try {
    response = await fetch(
      apiUrl(`/api/conversations/${conversationId}/${path}`),
      {
        method: "POST",
        headers: headers(body !== undefined),
        credentials: "same-origin",
        body,
      },
    );
  } catch {
    throw new ApiError(0, "unreachable", UNREACHABLE);
  }
  if (!response.ok || !response.body) throw await failure(response);
  await readStream(response.body, onEvent);
}

// --- Memory consent (task 9.1) ------------------------------------------------------------

export type Consent = Schema<"ConsentOut">;
export interface ConsentChoice {
  preferences: boolean;
  work_context: boolean;
}

/** The memory policy and the person's choices; `needs_answer` shows the consent card. */
export function getConsent(): Promise<Consent> {
  return call(api.GET("/api/me/consent"));
}

/** Save the choices for the policy version the person saw (409: the text changed). */
export function saveConsent(
  choice: ConsentChoice,
  policyVersion: string,
): Promise<Consent> {
  return call(
    api.PUT("/api/me/consent", {
      body: { ...choice, policy_version: policyVersion },
    }),
  );
}
