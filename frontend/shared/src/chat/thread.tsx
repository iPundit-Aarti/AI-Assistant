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
import { ArrowUp, FileText, Paperclip, Square, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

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
import { type Assistant, uploadChatFile } from "./client";
import { ConsentPrompt } from "./consent";
import { GrowingTextarea } from "./grow";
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

/** Files are uploaded to the conversation when the message is sent. */
function attachmentAdapter(
  ensureConversation: () => Promise<string>,
): AttachmentAdapter {
  return {
    accept: "*", // the server checks the type and size and says what's wrong
    async add({ file }) {
      return {
        id: `${file.name}-${file.size}-${file.lastModified}`,
        type: file.type.startsWith("image/") ? "image" : "document",
        name: file.name,
        contentType: file.type,
        file,
        status: { type: "requires-action", reason: "composer-send" },
      };
    },
    async remove() {},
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
        toast.error(
          error instanceof Error && error.message
            ? `${attachment.name}: ${error.message}`
            : `${attachment.name} couldn't be attached.`,
        );
        throw error;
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
      {uploading && <span className="text-muted">Uploading…</span>}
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
  container,
}: {
  onStop: () => void;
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
          <div className="flex flex-wrap gap-2" aria-label="Files to send">
            <ComposerPrimitive.Attachments
              components={{ Attachment: ComposerFile }}
            />
          </div>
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
  /** Where floating parts render (the widget's shadow root). */
  container?: HTMLElement | null;
  /** The person's settings page, linked from the memory consent card (web app only). */
  settingsHref?: string;
  className?: string;
}

export function ChatThread({
  chat,
  assistant,
  onOpenCitation,
  onRequestHuman,
  container,
  settingsHref,
  className,
}: ChatThreadProps) {
  const {
    state,
    send,
    stop,
    regenerate,
    edit,
    feedback,
    answerTool,
    ensureConversation,
    cancelHuman,
    leaveMessage,
  } = chat;
  const attachments = useMemo(
    () => attachmentAdapter(ensureConversation),
    [ensureConversation],
  );
  const runtime = useExternalStoreRuntime<ChatMessage>({
    messages: state.messages,
    isRunning: state.running,
    convertMessage,
    onNew: async (message) => {
      const files: MessageFile[] = (message.attachments ?? []).map((a) => ({
        id: a.id,
        name: a.name,
        mime: a.contentType ?? "",
        size: a.file?.size ?? 0,
      }));
      // The API needs words: files sent on their own get a plain question.
      const text =
        textOf(message) ||
        (files.length === 1
          ? "Please look at the attached file."
          : files.length > 1
            ? "Please look at the attached files."
            : "");
      if (text) await send(text, files);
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
                      onAnswerTool={answerTool}
                      onRequestHuman={onRequestHuman}
                      container={container}
                    />
                  ) : null;
                }}
              </ThreadPrimitive.Messages>
            </div>
          )}
        </ThreadPrimitive.Viewport>
        <div className="flex flex-col gap-2 border-t border-border bg-surface px-4 pt-3 pb-2">
          <ConsentPrompt settingsHref={settingsHref} />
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
          <Composer onStop={() => void stop()} container={container} />
        </div>
      </ThreadPrimitive.Root>
    </AssistantRuntimeProvider>
  );
}
