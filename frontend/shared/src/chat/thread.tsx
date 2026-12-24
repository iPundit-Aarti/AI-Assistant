/*
 * The conversation thread (DESIGN §17.2), built on assistant-ui primitives: the viewport
 * keeps the newest text in view unless the person scrolled up; the composer grows with
 * the text, sends on Enter (Shift+Enter for a new line), takes files by button, drag and
 * drop or paste, and turns into Stop while an answer is written. Our own state
 * (`useChat`) is the source of truth; assistant-ui reads it as an external store.
 * Shared with the widget (task 7.1): floating parts take `container`.
 */
import {
  type AppendMessage,
  AssistantRuntimeProvider,
  type AttachmentAdapter,
  AttachmentPrimitive,
  ComposerPrimitive,
  type ThreadMessageLike,
  ThreadPrimitive,
  useAuiState,
  useExternalStoreRuntime,
} from "@assistant-ui/react";
import {
  ArrowUp,
  Database,
  FileText,
  Paperclip,
  Square,
  X,
} from "lucide-react";
import { type ChangeEvent, useEffect, useMemo, useRef, useState } from "react";

import { ApiError } from "../api";
import {
  Button,
  Tooltip,
  TooltipContent,
  TooltipTrigger,
  buttonVariants,
  cn,
  focusRing,
  toast,
} from "../ui";
import {
  type Assistant,
  type SourceActionCard,
  routeSourceIntent,
  startSourceImport,
  uploadChatFile,
  uploadSourceImportBatchFile,
  uploadSourceUpdate,
} from "./client";
import { ConsentPrompt } from "./consent";
import { GrowingTextarea } from "./grow";
import { SEARCH_SHORTCUT, searchShortcut } from "./search-link";
import { selectSourceFiles } from "./source-files";
import { HandoverBar } from "./handover";
import { MessageView, fileSize } from "./messages";
import {
  type ChatMessage,
  type Citation,
  type MessageFile,
  lastQuestionIndex,
} from "./state";
import type { ChatController } from "./useChat";

const MAX_FILES = 5; // per message, as the server allows
let attachmentCounter = 0;

function localAttachmentId(): string {
  attachmentCounter += 1;
  return `attachment-${Date.now()}-${attachmentCounter}`;
}

function convertMessage(message: ChatMessage): ThreadMessageLike {
  return {
    id: message.id,
    role: message.role === "user" ? "user" : "assistant", // an agent's reply too
    content: message.text,
    status:
      message.role === "user"
        ? undefined
        : message.status === "streaming"
          ? { type: "running" }
          : message.status === "error"
            ? { type: "incomplete", reason: "error" }
            : message.status === "stopped"
              ? { type: "incomplete", reason: "cancelled" }
              : { type: "complete", reason: "stop" },
  };
}

function textOf(message: AppendMessage): string {
  return message.content
    .map((part) => (part.type === "text" ? part.text : ""))
    .join("")
    .trim();
}

function mayBeSourceCommand(text: string): boolean {
  return /^(?:please\s+)?(?:add sources?|add files?|upload sources?|create folder\b|delete sources?|remove folder|i want to delete some sources|update source|modify source|replace source|(?:show\s+)?(?:older|archived)\s+files|show\s+all\s+sources|list\s+sources|show\s+all\s+documents|show\s+all\s+files)[.! ]*$/i.test(
    text.trim(),
  );
}

/** Files are uploaded to the conversation when the message is sent. */
function attachmentAdapter(
  ensureConversation: () => Promise<string>,
  failures: Map<string, string>,
): AttachmentAdapter {
  return {
    accept: "*", // the server checks the type and size and says what's wrong
    async add({ file }) {
      return {
        id: localAttachmentId(),
        type: file.type.startsWith("image/") ? "image" : "document",
        name: file.name,
        contentType: file.type,
        file,
        status: { type: "requires-action", reason: "composer-send" },
      };
    },
    async remove(attachment) {
      failures.delete(attachment.id);
    },
    async send(attachment) {
      try {
        const conversationId = await ensureConversation();
        const saved = await uploadChatFile(conversationId, attachment.file);
        return {
          ...attachment,
          id: saved.id,
          contentType: saved.mime_type,
          status: { type: "complete" },
          content: [],
        };
      } catch (error) {
        const reason =
          error instanceof Error && error.message
            ? error.message
            : "This file couldn't be attached.";
        failures.set(attachment.id, reason);
        toast.error(`${attachment.name}: ${reason}`);
        return {
          ...attachment,
          status: { type: "complete" },
          content: [],
        };
      }
    },
  };
}

// --- Composer -----------------------------------------------------------------------------

function ComposerFile() {
  const attachment = useAuiState((s) => s.attachment);
  const file = attachment.file;
  const isImage = attachment.type === "image" && file !== undefined;
  const [thumbnail] = useState(() =>
    isImage && file ? URL.createObjectURL(file) : null,
  );
  useEffect(
    () => () => {
      if (thumbnail) URL.revokeObjectURL(thumbnail);
    },
    [thumbnail],
  );
  const uploading = attachment.status.type === "running";
  return (
    <AttachmentPrimitive.Root className="flex items-center gap-2 rounded-control border border-border bg-surface px-2 py-1 text-small">
      {thumbnail ? (
        <img
          src={thumbnail}
          alt=""
          className="size-8 rounded-control border border-border object-cover"
        />
      ) : (
        <FileText className="size-4 text-muted" aria-hidden="true" />
      )}
      <span className="max-w-40 truncate">
        <AttachmentPrimitive.Name />
      </span>
      {file && <span className="text-muted">{fileSize(file.size)}</span>}
      {uploading && <span className="text-muted">Reading</span>}
      <AttachmentPrimitive.Remove
        aria-label={`Remove ${attachment.name}`}
        className={cn(
          "inline-flex size-8 items-center justify-center rounded-control text-muted hover:bg-surface-hover hover:text-text",
          focusRing,
        )}
      >
        <X className="size-4" aria-hidden="true" />
      </AttachmentPrimitive.Remove>
    </AttachmentPrimitive.Root>
  );
}

function Composer({
  onStop,
  onAddSource,
  sourceBusy,
  isAdmin,
  container,
}: {
  onStop: () => void;
  onAddSource?: () => void;
  sourceBusy?: boolean;
  isAdmin?: boolean;
  container?: HTMLElement | null;
}) {
  const running = useAuiState((s) => s.thread.isRunning);
  const files = useAuiState((s) => s.composer.attachments.length);
  return (
    <ComposerPrimitive.Root className="mx-auto w-full max-w-[760px]">
      <ComposerPrimitive.AttachmentDropzone
        className={cn(
          "flex flex-col gap-2 rounded-card border border-border-control bg-surface-raised p-2",
          "focus-within:border-accent data-[dragging=true]:border-accent data-[dragging=true]:bg-accent-subtle",
        )}
      >
        {files > 0 && (
          <>
            <div className="flex flex-wrap gap-2" aria-label="Files to send">
              <ComposerPrimitive.Attachments
                components={{ Attachment: ComposerFile }}
              />
            </div>
            <p className="text-small text-muted">Only you can see this file.</p>
          </>
        )}
        <div className="flex items-end gap-2">
          <Tooltip>
            <TooltipTrigger asChild>
              <ComposerPrimitive.AddAttachment
                multiple
                disabled={files >= MAX_FILES}
                aria-label="Attach files or images"
                className={cn(
                  buttonVariants({ variant: "ghost", size: "icon" }),
                  "text-muted",
                )}
              >
                <Paperclip aria-hidden="true" />
              </ComposerPrimitive.AddAttachment>
            </TooltipTrigger>
            <TooltipContent container={container}>
              Attach files or images (up to {MAX_FILES})
            </TooltipContent>
          </Tooltip>
          {isAdmin && onAddSource && (
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  aria-label="Add source"
                  disabled={sourceBusy}
                  onClick={onAddSource}
                  className="shrink-0 text-muted"
                >
                  {sourceBusy ? (
                    <span className="text-xs">…</span>
                  ) : (
                    <Database aria-hidden="true" />
                  )}
                </Button>
              </TooltipTrigger>
              <TooltipContent container={container}>
                Add a file to company sources or personal data sets
              </TooltipContent>
            </Tooltip>
          )}
          <ComposerPrimitive.Input
            aria-label="Your question"
            placeholder="Ask a question"
            submitMode="enter"
            addAttachmentOnPaste
            asChild
          >
            {/* Measures itself, never with a copy in the page (see grow.tsx). */}
            <GrowingTextarea
              maxRows={8}
              className="min-h-9 flex-1 resize-none bg-transparent py-1.5 text-body text-text outline-none placeholder:text-muted"
            />
          </ComposerPrimitive.Input>
          {running ? (
            <Button
              type="button"
              variant="secondary"
              onClick={onStop}
              aria-label="Stop the answer"
            >
              <Square aria-hidden="true" />
              Stop
            </Button>
          ) : (
            <ComposerPrimitive.Send
              aria-label="Send"
              className={buttonVariants({ variant: "primary", size: "icon" })}
            >
              <ArrowUp aria-hidden="true" />
            </ComposerPrimitive.Send>
          )}
        </div>
      </ComposerPrimitive.AttachmentDropzone>
      <p className="mt-1 px-2 text-small text-muted">
        Enter sends, Shift+Enter adds a new line. Answers can be wrong: check
        the sources.
      </p>
    </ComposerPrimitive.Root>
  );
}

// --- Empty state --------------------------------------------------------------------------

const EXAMPLE_QUESTIONS = [
  "What can you help me with?",
  "How do I request time off?",
  "Where can I find the travel policy?",
];

function EmptyChat({
  assistant,
  onAsk,
}: {
  assistant?: Assistant | null;
  onAsk: (question: string) => void;
}) {
  const questions = assistant?.suggested_questions?.length
    ? assistant.suggested_questions
    : EXAMPLE_QUESTIONS;
  return (
    <div className="flex flex-1 flex-col items-center justify-center gap-6 py-12 text-center">
      <div className="flex flex-col gap-2">
        <h2 className="text-heading font-semibold">
          {assistant?.greeting ?? "Ask a question to get started."}
        </h2>
        <p className="text-muted">
          Answers come from your company’s documents, with the sources they
          used.
        </p>
      </div>
      <ul
        className="flex w-full max-w-lg flex-col gap-2"
        aria-label="Suggested questions"
      >
        {questions.map((question) => (
          <li key={question}>
            <button
              type="button"
              onClick={() => onAsk(question)}
              className={cn(
                "w-full rounded-card border border-border bg-surface-raised px-4 py-2.5 text-left hover:border-accent hover:bg-surface-hover",
                focusRing,
              )}
            >
              {question}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

// --- Thread -------------------------------------------------------------------------------

export interface ChatThreadProps {
  chat: ChatController;
  assistant?: Assistant | null;
  onOpenCitation: (citation: Citation) => void;
  onRequestHuman?: () => void;
  settingsHref?: string;
  isAdmin?: boolean;
  onSourceImportComplete?: (conversationId: string) => void;
  /** Where floating parts render (the widget's shadow root). */
  container?: HTMLElement | null;
  className?: string;
}

export function ChatThread({
  chat,
  assistant,
  onOpenCitation,
  onRequestHuman,
  settingsHref,
  isAdmin = false,
  onSourceImportComplete,
  container,
  className,
}: ChatThreadProps) {
  const {
    state,
    send,
    stop,
    regenerate,
    edit,
    feedback,
    ensureConversation,
    cancelHuman,
    leaveMessage,
  } = chat;
  const [sourceBusy, setSourceBusy] = useState(false);
  const [sourceUploadProgress, setSourceUploadProgress] = useState<
    Record<string, number>
  >({});
  const attachmentFailures = useMemo(() => new Map<string, string>(), []);
  const sourceFileInput = useRef<HTMLInputElement>(null);
  const retryActionId = useRef<string | null>(null);
  const wasNewConversation = useRef(false);
  function chooseSourceFile(actionId: string | null = null) {
    retryActionId.current = actionId;
    if (!actionId) wasNewConversation.current = chat.conversationId === null;
    sourceFileInput.current?.click();
  }
  async function uploadSourceFile(event: ChangeEvent<HTMLInputElement>) {
    const selection = selectSourceFiles(event.target.files ?? []);
    const files = selection.files;
    event.target.value = "";
    if (files.length === 0) return;
    if (selection.rejected_names.length) {
      toast.error(
        `${selection.rejected_names.join(", ")}: the 11th file is rejected; a batch can contain at most 10 files.`,
      );
    }
    setSourceBusy(true);
    setSourceUploadProgress({});
    let uploadStarted = false;
    try {
      const currentId = await ensureConversation();
      const existingActionId = retryActionId.current;
      retryActionId.current = null;
      let actionId = existingActionId;
      if (!actionId) {
        const started = await startSourceImport(currentId);
        actionId = started.action_id;
        chat.updateSourceAction(started.card);
      }
      if (!actionId) throw new Error("Could not start the source import.");
      uploadStarted = true;
      let next = 0;
      let latest: SourceActionCard | null = null;
      const updateCard = state.messages
        .map((message) => message.sourceAction)
        .find((card) => card?.action_id === actionId);
      const uploadOne = async () => {
        while (next < files.length) {
          const selected = files[next++];
          if (!selected) return;
          if (updateCard?.status === "update_file_required") {
            if (next !== 1) continue;
            const uploaded = await uploadSourceUpdate(
              currentId,
              actionId,
              selected,
            );
            chat.updateSourceAction(uploaded.card);
            continue;
          }
          const uploaded = await uploadSourceImportBatchFile(
            currentId,
            actionId,
            selected,
            (progress) =>
              setSourceUploadProgress((current) => ({
                ...current,
                [selected.name]: progress,
              })),
          );
          const byId = new Map(
            [...(latest?.files ?? []), ...(uploaded.card.files ?? [])].map(
              (item) => [item.id, item],
            ),
          );
          latest = {
            ...uploaded.card,
            files: Array.from(byId.values()),
            file_count: byId.size,
          };
          chat.updateSourceAction(latest);
        }
      };
      await Promise.all(
        Array.from({ length: Math.min(3, files.length) }, () => uploadOne()),
      );
      if (wasNewConversation.current) onSourceImportComplete?.(currentId);
    } catch (error) {
      if (uploadStarted && error instanceof ApiError)
        toast.error(error.message);
    } finally {
      setSourceBusy(false);
      setSourceUploadProgress({});
      retryActionId.current = null;
    }
  }
  const attachments = useMemo(
    () => attachmentAdapter(ensureConversation, attachmentFailures),
    [ensureConversation, attachmentFailures],
  );
  const runtime = useExternalStoreRuntime<ChatMessage>({
    messages: state.messages,
    isRunning: state.running,
    convertMessage,
    onNew: async (message) => {
      const files: MessageFile[] = (message.attachments ?? []).map((a) => {
        const error = attachmentFailures.get(a.id);
        attachmentFailures.delete(a.id);
        return {
          id: error ? "" : a.id,
          name: a.name,
          mime: a.contentType ?? "",
          size: a.file?.size ?? 0,
          status: error ? "failed" : "ready",
          error,
        };
      });
      // The API needs words: files sent on their own get a plain question.
      const text =
        textOf(message) ||
        (files.length === 1
          ? "Please look at the attached file."
          : files.length > 1
            ? "Please look at the attached files."
            : "");
      if (!text) return;
      const allFilesFailed =
        files.length > 0 && files.every((file) => file.status === "failed");
      if (
        !allFilesFailed &&
        (mayBeSourceCommand(text) || (isAdmin && files.length > 0))
      ) {
        try {
          const conversationId = await ensureConversation();
          const result = await routeSourceIntent(
            conversationId,
            text,
            files
              .filter((file) => file.status !== "failed")
              .map((file) => file.id),
          );
          if (result.matched) {
            if (result.refusal) toast.error(result.refusal);
            if (result.card) chat.updateSourceAction(result.card);
            return;
          }
        } catch (error) {
          toast.error(
            error instanceof Error
              ? error.message
              : "The source command failed.",
          );
          return;
        }
      }
      // "yes" / "search online" (while a card is open) or "search on <site>".
      if (files.length === 0 && SEARCH_SHORTCUT.test(text)) {
        const open = [...state.messages]
          .reverse()
          .find((m) => m.searchOffer)?.searchOffer;
        try {
          const conversationId = await ensureConversation();
          const result = await searchShortcut(
            conversationId,
            text,
            open?.offer_id ?? null,
          );
          if (result.offer) {
            chat.setSearchOffer({
              ...result.offer,
              open: true,
              sourceId: result.source_id ?? null,
            });
            return;
          }
        } catch {
          // Not a shortcut after all: ask it as a question.
        }
      }
      await send(text, files);
    },
    onCancel: stop,
    adapters: { attachments },
  });
  const byId = new Map(state.messages.map((m) => [m.id, m]));
  const lastAnswer = [...state.messages]
    .reverse()
    .find((m) => m.role === "assistant");
  // Only the last question can be edited (pilot request 2026-12-14): not while an
  // answer is written, nor once support is involved or a person replied after it.
  const questionAt = lastQuestionIndex(state.messages);
  const lastQuestion = state.messages[questionAt];
  const editable =
    chat.conversationId !== null &&
    !state.running &&
    state.handover.state !== "waiting_for_agent" &&
    state.handover.state !== "with_agent" &&
    !state.messages.slice(questionAt + 1).some((m) => m.role === "agent");

  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <ThreadPrimitive.Root className={cn("flex min-h-0 flex-col", className)}>
        <ThreadPrimitive.Viewport
          className="flex min-h-0 flex-1 flex-col overflow-y-auto px-4"
          aria-label="Conversation"
        >
          {state.messages.length === 0 ? (
            <EmptyChat assistant={assistant} onAsk={(q) => void send(q)} />
          ) : (
            <div className="mx-auto flex w-full max-w-[760px] flex-col gap-6 py-6">
              <ThreadPrimitive.Messages>
                {({ message }) => {
                  const ours = byId.get(message.id);
                  return ours ? (
                    <MessageView
                      message={ours}
                      isLastAnswer={ours === lastAnswer}
                      canEdit={editable && ours === lastQuestion}
                      running={state.running}
                      onOpenCitation={onOpenCitation}
                      onRegenerate={() => void regenerate()}
                      onEdit={(text) => void edit(text)}
                      onFeedback={feedback}
                      onRequestHuman={onRequestHuman}
                      isAdmin={isAdmin}
                      conversationId={chat.conversationId}
                      onSourceActionUpdate={chat.updateSourceAction}
                      onCloseSearchOffer={() => chat.setSearchOffer(null)}
                      onAskAboutAttachments={async (response) => {
                        if (!response.text) return;
                        await send(
                          response.text,
                          (response.attachments ?? []).map((file) => ({
                            id: file.id,
                            name: file.name,
                            mime: file.mime,
                            size: file.size,
                            status: "ready",
                          })),
                        );
                      }}
                      onRemoveFile={chat.removeFile}
                      onAnswerTool={(callId, allow) =>
                        chat.answerTool(callId, allow)
                      }
                      onRetrySourceUpload={(actionId) =>
                        chooseSourceFile(actionId)
                      }
                      sourceUploadProgress={sourceUploadProgress}
                      container={container}
                    />
                  ) : null;
                }}
              </ThreadPrimitive.Messages>
            </div>
          )}
        </ThreadPrimitive.Viewport>
        <div className="flex flex-col gap-2 border-t border-border bg-surface px-4 pt-3 pb-2">
          {state.messages.length > 0 && (
            <div className="mx-auto flex w-full max-w-[760px]">
              <HandoverBar
                state={state.handover.state}
                agentName={state.handover.agentName}
                desk={state.desk}
                onRequestHuman={onRequestHuman}
                onCancel={() => void cancelHuman()}
                onLeaveMessage={leaveMessage}
              />
            </div>
          )}
          {isAdmin && (
            <input
              ref={sourceFileInput}
              type="file"
              multiple
              accept=".pdf,.doc,.docx,.ppt,.pptx,.xls,.xlsx,.csv,.md,.txt,.html,.htm,.eml,.png,.jpg,.jpeg"
              className="sr-only"
              aria-label="Choose a source file"
              onChange={(event) => void uploadSourceFile(event)}
            />
          )}
          <ConsentPrompt settingsHref={settingsHref} />
          <Composer
            onStop={() => void stop()}
            onAddSource={isAdmin ? () => chooseSourceFile() : undefined}
            sourceBusy={sourceBusy}
            isAdmin={isAdmin}
            container={container}
          />
        </div>
      </ThreadPrimitive.Root>
    </AssistantRuntimeProvider>
  );
}
