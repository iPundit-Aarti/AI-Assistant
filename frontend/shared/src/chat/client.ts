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
export type SourceActionCard = Schema<"SourceActionCard">;
export type SourceActionResponse = Schema<"StartOut">;
export type SourceAudienceDirectory = Schema<"AudienceDirectory">;
export type SourceFolderDirectory = Schema<"SourceFolderDirectory">;
export type SourceIntentResponse = Schema<"SourceIntentOut">;
export type AttachmentChoiceResponse = Schema<"AttachmentChoiceOut">;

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

export function getSourceAudiences(
  conversationId: string,
): Promise<SourceAudienceDirectory> {
  return call(
    api.GET("/api/conversations/{conversation_id}/source-import/audiences", {
      params: { path: { conversation_id: conversationId } },
    }),
  );
}

export function getSourceFolders(
  conversationId: string,
): Promise<SourceFolderDirectory> {
  return call(
    api.GET("/api/conversations/{conversation_id}/source-import/folders", {
      params: { path: { conversation_id: conversationId } },
    }),
  );
}

export function startSourceImport(
  conversationId: string,
): Promise<SourceActionResponse> {
  return call(
    api.POST("/api/conversations/{conversation_id}/source-import", {
      params: { path: { conversation_id: conversationId } },
    }),
  );
}

export function routeSourceIntent(
  conversationId: string,
  text: string,
  fileIds: string[],
): Promise<SourceIntentResponse> {
  return call(
    api.POST("/api/conversations/{conversation_id}/source-import/intent", {
      params: { path: { conversation_id: conversationId } },
      body: { text, file_ids: fileIds },
    }),
  );
}

export function chooseAttachmentIntent(
  conversationId: string,
  actionId: string,
  choice: "ask" | "add",
): Promise<AttachmentChoiceResponse> {
  return call(
    api.POST(
      "/api/conversations/{conversation_id}/source-import/{action_id}/attachment-choice",
      {
        params: {
          path: { conversation_id: conversationId, action_id: actionId },
        },
        body: { choice },
      },
    ),
  );
}

export function setSourceImportFolder(
  conversationId: string,
  actionId: string,
  body: Schema<"FolderIn">,
): Promise<SourceActionResponse> {
  return call(
    api.POST(
      "/api/conversations/{conversation_id}/source-import/{action_id}/folder",
      {
        params: {
          path: { conversation_id: conversationId, action_id: actionId },
        },
        body,
      },
    ),
  );
}

export function setSourceImportFolderName(
  conversationId: string,
  actionId: string,
  name: string,
): Promise<SourceActionResponse> {
  return call(
    api.POST(
      "/api/conversations/{conversation_id}/source-import/{action_id}/folder-name",
      {
        params: {
          path: { conversation_id: conversationId, action_id: actionId },
        },
        body: { name },
      },
    ),
  );
}

export function removeSourceImportFile(
  conversationId: string,
  actionId: string,
  fileId: string,
): Promise<SourceActionResponse> {
  return call(
    api.DELETE(
      "/api/conversations/{conversation_id}/source-import/{action_id}/files/{file_id}",
      {
        params: {
          path: {
            conversation_id: conversationId,
            action_id: actionId,
            file_id: fileId,
          },
        },
      },
    ),
  );
}

export function selectSourceDeletion(
  conversationId: string,
  actionId: string,
  body: Schema<"DeleteSelectionIn">,
): Promise<SourceActionResponse> {
  return call(
    api.POST(
      "/api/conversations/{conversation_id}/source-import/{action_id}/delete/select",
      {
        params: {
          path: { conversation_id: conversationId, action_id: actionId },
        },
        body,
      },
    ),
  );
}

export function confirmSourceDeletion(
  conversationId: string,
  actionId: string,
): Promise<SourceActionResponse> {
  return call(
    api.POST(
      "/api/conversations/{conversation_id}/source-import/{action_id}/delete/confirm",
      {
        params: {
          path: { conversation_id: conversationId, action_id: actionId },
        },
        body: { confirmed: true, broaden_confirmed: false },
      },
    ),
  );
}

export function chooseDeleteAccess(
  conversationId: string,
  actionId: string,
  body: Schema<"AccessIn">,
): Promise<SourceActionResponse> {
  return call(
    api.POST(
      "/api/conversations/{conversation_id}/source-import/{action_id}/delete/access",
      {
        params: {
          path: { conversation_id: conversationId, action_id: actionId },
        },
        body,
      },
    ),
  );
}

export function confirmDeleteAccess(
  conversationId: string,
  actionId: string,
  broadenConfirmed: boolean,
): Promise<SourceActionResponse> {
  return call(
    api.POST(
      "/api/conversations/{conversation_id}/source-import/{action_id}/delete/access/confirm",
      {
        params: {
          path: { conversation_id: conversationId, action_id: actionId },
        },
        body: { confirmed: true, broaden_confirmed: broadenConfirmed },
      },
    ),
  );
}

export function confirmSourceArchive(
  conversationId: string,
  actionId: string,
): Promise<SourceActionResponse> {
  return call(
    api.POST(
      "/api/conversations/{conversation_id}/source-import/{action_id}/archive/confirm",
      {
        params: {
          path: { conversation_id: conversationId, action_id: actionId },
        },
        body: { confirmed: true, broaden_confirmed: false },
      },
    ),
  );
}

export function refreshSourceAction(
  conversationId: string,
  actionId: string,
): Promise<SourceActionResponse> {
  return call(
    api.GET("/api/conversations/{conversation_id}/source-import/{action_id}", {
      params: {
        path: { conversation_id: conversationId, action_id: actionId },
      },
    }),
  );
}

export async function downloadSourceFile(
  conversationId: string,
  actionId: string,
  fileId: string,
): Promise<Blob> {
  return downloadBlob(
    `/api/conversations/${conversationId}/source-import/${actionId}/documents/${fileId}/download`,
  );
}

export async function downloadOlderFile(
  conversationId: string,
  actionId: string,
  archiveId: string,
): Promise<Blob> {
  return downloadBlob(
    `/api/conversations/${conversationId}/source-import/${actionId}/archives/${archiveId}/download`,
  );
}

export async function downloadAllOlderFiles(
  conversationId: string,
  actionId: string,
): Promise<Blob> {
  return downloadBlob(
    `/api/conversations/${conversationId}/source-import/${actionId}/older-files/download-all`,
  );
}

async function downloadBlob(path: string): Promise<Blob> {
  const response = await fetch(apiUrl(path), {
    headers: authHeaders(),
    credentials: "same-origin",
  });
  if (!response.ok) throw await failure(response);
  return response.blob();
}

export function selectSourceUpdate(
  conversationId: string,
  actionId: string,
  sourceId: string,
): Promise<SourceActionResponse> {
  return call(
    api.POST(
      "/api/conversations/{conversation_id}/source-import/{action_id}/update/select",
      {
        params: {
          path: { conversation_id: conversationId, action_id: actionId },
        },
        body: { source_id: sourceId },
      },
    ),
  );
}

export async function uploadSourceUpdate(
  conversationId: string,
  actionId: string,
  file: File,
): Promise<SourceActionResponse> {
  const form = new FormData();
  form.append("file", file, file.name);
  const response = await fetch(
    apiUrl(
      `/api/conversations/${conversationId}/source-import/${actionId}/update/file`,
    ),
    {
      method: "POST",
      body: form,
      headers: headers(false),
      credentials: "same-origin",
    },
  );
  if (!response.ok) throw await failure(response);
  return (await response.json()) as SourceActionResponse;
}

export function setSourceImportWebsite(
  conversationId: string,
  actionId: string,
  url: string,
): Promise<SourceActionResponse> {
  return call(
    api.POST(
      "/api/conversations/{conversation_id}/source-import/{action_id}/website",
      {
        params: {
          path: { conversation_id: conversationId, action_id: actionId },
        },
        body: { url },
      },
    ),
  );
}

export function setSourceImportWebsiteMode(
  conversationId: string,
  actionId: string,
  mode: "indexed" | "live",
): Promise<SourceActionResponse> {
  return call(
    api.POST(
      "/api/conversations/{conversation_id}/source-import/{action_id}/website/mode",
      {
        params: {
          path: { conversation_id: conversationId, action_id: actionId },
        },
        body: { mode },
      },
    ),
  );
}

export function updateSourceWebsite(
  conversationId: string,
  actionId: string,
  url: string,
  mode: "indexed" | "live",
): Promise<SourceActionResponse> {
  return call(
    api.POST(
      "/api/conversations/{conversation_id}/source-import/{action_id}/website/update",
      {
        params: {
          path: { conversation_id: conversationId, action_id: actionId },
        },
        body: { url, mode },
      },
    ),
  );
}

export function confirmSourceWebsiteUpdate(
  conversationId: string,
  actionId: string,
): Promise<SourceActionResponse> {
  return call(
    api.POST(
      "/api/conversations/{conversation_id}/source-import/{action_id}/website/update/confirm",
      {
        params: {
          path: { conversation_id: conversationId, action_id: actionId },
        },
        body: { confirmed: true, broaden_confirmed: false },
      },
    ),
  );
}

export function confirmSourceUpdate(
  conversationId: string,
  actionId: string,
): Promise<SourceActionResponse> {
  return call(
    api.POST(
      "/api/conversations/{conversation_id}/source-import/{action_id}/update/confirm",
      {
        params: {
          path: { conversation_id: conversationId, action_id: actionId },
        },
        body: { confirmed: true, broaden_confirmed: false },
      },
    ),
  );
}

export async function uploadSourceImportFile(
  conversationId: string,
  actionId: string,
  file: File,
): Promise<SourceActionResponse> {
  const form = new FormData();
  form.append("file", file, file.name);
  let response: Response;
  try {
    response = await fetch(
      apiUrl(
        `/api/conversations/${conversationId}/source-import/${actionId}/file`,
      ),
      {
        method: "POST",
        body: form,
        headers: headers(false),
        credentials: "same-origin",
      },
    );
  } catch {
    throw new ApiError(0, "unreachable", UNREACHABLE);
  }
  if (!response.ok) throw await failure(response);
  return (await response.json()) as SourceActionResponse;
}

export function uploadSourceImportBatchFile(
  conversationId: string,
  actionId: string,
  file: File,
  onProgress: (progress: number) => void,
): Promise<SourceActionResponse> {
  const form = new FormData();
  form.append("files", file, file.name);
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open(
      "POST",
      apiUrl(
        `/api/conversations/${conversationId}/source-import/${actionId}/file`,
      ),
    );
    request.withCredentials = true;
    new Headers(headers(false)).forEach((value, key) =>
      request.setRequestHeader(key, value),
    );
    request.upload.addEventListener("progress", (event) => {
      if (event.lengthComputable)
        onProgress(event.total > 0 ? event.loaded / event.total : 0);
    });
    request.addEventListener("error", () =>
      reject(new ApiError(0, "unreachable", UNREACHABLE)),
    );
    request.addEventListener("load", () => {
      if (request.status < 200 || request.status >= 300) {
        let body: Partial<{ code: string; message: string }> = {};
        try {
          body = JSON.parse(request.responseText) as typeof body;
        } catch {
          body = {};
        }
        reject(
          new ApiError(
            request.status,
            body.code ?? "http_error",
            body.message ?? `The request failed (${request.status}).`,
          ),
        );
        return;
      }
      try {
        resolve(JSON.parse(request.responseText) as SourceActionResponse);
      } catch {
        reject(
          new ApiError(
            request.status,
            "invalid_response",
            "The response was invalid.",
          ),
        );
      }
    });
    request.send(form);
  });
}

export function setSourceImportType(
  conversationId: string,
  actionId: string,
  body: Schema<"TypeIn">,
): Promise<SourceActionResponse> {
  return call(
    api.POST(
      "/api/conversations/{conversation_id}/source-import/{action_id}/type",
      {
        params: {
          path: { conversation_id: conversationId, action_id: actionId },
        },
        body,
      },
    ),
  );
}

export function setSourceImportAccess(
  conversationId: string,
  actionId: string,
  body: Schema<"AccessIn">,
): Promise<SourceActionResponse> {
  return call(
    api.POST(
      "/api/conversations/{conversation_id}/source-import/{action_id}/access",
      {
        params: {
          path: { conversation_id: conversationId, action_id: actionId },
        },
        body,
      },
    ),
  );
}

export function setSourceImportExclusions(
  conversationId: string,
  actionId: string,
  body: Schema<"ExclusionsIn">,
): Promise<SourceActionResponse> {
  return call(
    api.POST(
      "/api/conversations/{conversation_id}/source-import/{action_id}/exclusions",
      {
        params: {
          path: { conversation_id: conversationId, action_id: actionId },
        },
        body,
      },
    ),
  );
}

export function confirmSourceImport(
  conversationId: string,
  actionId: string,
  broadenConfirmed = false,
): Promise<SourceActionResponse> {
  return call(
    api.POST(
      "/api/conversations/{conversation_id}/source-import/{action_id}/confirm",
      {
        params: {
          path: { conversation_id: conversationId, action_id: actionId },
        },
        body: { confirmed: true, broaden_confirmed: broadenConfirmed },
      },
    ),
  );
}

export function importSourceAction(
  conversationId: string,
  actionId: string,
): Promise<SourceActionResponse> {
  return call(
    api.POST(
      "/api/conversations/{conversation_id}/source-import/{action_id}/import",
      {
        params: {
          path: { conversation_id: conversationId, action_id: actionId },
        },
      },
    ),
  );
}

export function cancelSourceAction(
  conversationId: string,
  actionId: string,
): Promise<SourceActionResponse> {
  return call(
    api.POST(
      "/api/conversations/{conversation_id}/source-import/{action_id}/cancel",
      {
        params: {
          path: { conversation_id: conversationId, action_id: actionId },
        },
      },
    ),
  );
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

/** Remove a private chat file from this conversation. */
export function deleteChatFile(
  conversationId: string,
  fileId: string,
): Promise<unknown> {
  return call(
    api.DELETE("/api/conversations/{conversation_id}/files/{file_id}", {
      params: { path: { conversation_id: conversationId, file_id: fileId } },
    }),
  );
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
