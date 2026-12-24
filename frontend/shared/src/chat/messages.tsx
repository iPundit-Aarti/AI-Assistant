/*
 * One message in the thread (DESIGN §17.2): the person's question with its files (the
 * last one with an Edit button, pilot request 2026-12-14), or an
 * answer that streams as plain text growing in place (Markdown, citation chips), with
 * copy, regenerate and thumbs up/down under it; or a reply from a person in support,
 * with their name (task 10.3). Also the low-confidence hint, the placeholder for tool
 * confirmation (task 8.1) and the handover offer (the bar under the thread is in
 * handover.tsx).
 */
import {
  Check,
  Copy,
  FileText,
  Image as ImageIcon,
  Info,
  Loader2,
  Pencil,
  RotateCcw,
  ThumbsDown,
  ThumbsUp,
  UserRound,
  Wrench,
  X,
} from "lucide-react";
import {
  type KeyboardEvent,
  type ReactNode,
  useEffect,
  useRef,
  useState,
} from "react";
import Markdown, { type Components } from "react-markdown";
import rehypeSanitize from "rehype-sanitize";
import remarkGfm from "remark-gfm";

import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Label,
  Textarea,
  Tooltip,
  TooltipContent,
  TooltipTrigger,
  cn,
  toast,
} from "../ui";
import { citationNumber, markCitations } from "./cite";
import { CitationChip } from "./sources";
import { SearchOfferCard } from "./search-link";
import { SourceActionView } from "./source-action";
import type {
  ChatMessage,
  Citation,
  MessageFile,
  SourceActionCard,
  ToolConfirmation,
} from "./state";
import type { AttachmentChoiceResponse } from "./client";

/** Size in plain words ("2.4 MB"). */
export function fileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

// --- Answer text --------------------------------------------------------------------------

const markdownStyles = cn(
  "min-w-0 leading-[1.55] break-words",
  "[&_p]:my-2 [&_p:first-child]:mt-0 [&_p:last-child]:mb-0",
  "[&_ul]:my-2 [&_ul]:list-disc [&_ul]:pl-6 [&_ol]:my-2 [&_ol]:list-decimal [&_ol]:pl-6 [&_li]:my-1",
  "[&_h1]:mt-4 [&_h1]:mb-2 [&_h1]:text-heading [&_h1]:font-semibold",
  "[&_h2]:mt-4 [&_h2]:mb-2 [&_h2]:text-heading [&_h2]:font-semibold",
  "[&_h3]:mt-3 [&_h3]:mb-1 [&_h3]:font-semibold",
  "[&_code]:rounded [&_code]:bg-surface-sunken [&_code]:px-1 [&_code]:font-mono [&_code]:text-small",
  "[&_pre]:my-3 [&_pre]:overflow-x-auto [&_pre]:rounded-control [&_pre]:border [&_pre]:border-border [&_pre]:bg-surface-sunken [&_pre]:p-3",
  "[&_pre_code]:bg-transparent [&_pre_code]:p-0",
  "[&_blockquote]:border-l-2 [&_blockquote]:border-border [&_blockquote]:pl-3 [&_blockquote]:text-muted",
  "[&_table]:my-3 [&_table]:block [&_table]:overflow-x-auto [&_table]:text-table",
  "[&_th]:border [&_th]:border-border [&_th]:px-2 [&_th]:py-1 [&_th]:text-left",
  "[&_td]:border [&_td]:border-border [&_td]:px-2 [&_td]:py-1",
);

export interface AnswerTextProps {
  text: string;
  citations: Citation[];
  onOpenCitation: (citation: Citation) => void;
  container?: HTMLElement | null;
}

/** An answer's Markdown with its citation numbers as chips. */
export function AnswerText({
  text,
  citations,
  onOpenCitation,
  container,
}: AnswerTextProps) {
  const byNumber = new Map(citations.map((c) => [c.n, c]));
  const components: Components = {
    a: ({ href, children, ...props }) => {
      const { node, ...rest } = props;
      void node; // the Markdown syntax node; not an HTML attribute
      const n = citationNumber(href);
      const citation = n === null ? undefined : byNumber.get(n);
      if (citation) {
        return (
          <CitationChip
            citation={citation}
            onOpen={onOpenCitation}
            container={container}
          />
        );
      }
      return (
        <a
          {...rest}
          href={href}
          target="_blank"
          rel="noopener noreferrer"
          className="text-accent-text underline underline-offset-2"
        >
          {children}
        </a>
      );
    },
  };
  return (
    <div className={markdownStyles}>
      <Markdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[rehypeSanitize]}
        components={components}
      >
        {markCitations(text, byNumber.keys())}
      </Markdown>
    </div>
  );
}

// --- Small parts --------------------------------------------------------------------------

function IconAction({
  label,
  onClick,
  pressed,
  disabled,
  children,
  container,
}: {
  label: string;
  onClick: () => void;
  pressed?: boolean;
  disabled?: boolean;
  children: ReactNode;
  container?: HTMLElement | null;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          variant="ghost"
          size="icon"
          className={cn("size-8 text-muted", pressed && "text-accent-text")}
          aria-label={label}
          aria-pressed={pressed}
          disabled={disabled}
          onClick={onClick}
        >
          {children}
        </Button>
      </TooltipTrigger>
      <TooltipContent container={container}>{label}</TooltipContent>
    </Tooltip>
  );
}

function FileChips({
  files,
  onRemove,
}: {
  files: MessageFile[];
  onRemove?: (fileId: string) => Promise<void>;
}) {
  if (files.length === 0) return null;
  return (
    <>
      <ul
        className="flex flex-wrap justify-end gap-2"
        aria-label="Attached files"
      >
        {files.map((file) => {
          const Icon = file.mime.startsWith("image/") ? ImageIcon : FileText;
          const status = file.status ?? "ready";
          return (
            <li
              key={file.id || file.name}
              className="flex items-center gap-2 rounded-control border border-border bg-surface-raised px-2 py-1 text-small"
            >
              <Icon className="size-4 text-muted" aria-hidden="true" />
              <span className="max-w-48 truncate">{file.name}</span>
              {file.size > 0 && (
                <span className="text-muted">{fileSize(file.size)}</span>
              )}
              <span className="text-muted">
                {status === "failed"
                  ? `Failed${file.error ? `: ${file.error}` : ""}`
                  : status === "reading"
                    ? "Reading"
                    : "Ready"}
              </span>
              {status === "ready" && file.id && onRemove && (
                <Button
                  variant="ghost"
                  size="icon"
                  className="size-7"
                  aria-label={`Remove ${file.name}`}
                  onClick={() =>
                    void onRemove(file.id).catch(() =>
                      toast.error(
                        "Couldn't remove this file. Please try again.",
                      ),
                    )
                  }
                >
                  <X className="size-4" aria-hidden="true" />
                </Button>
              )}
            </li>
          );
        })}
      </ul>
      <p className="text-right text-small text-muted">
        Only you can see this file.
      </p>
    </>
  );
}

/** Shown under an answer whose sources didn't support it well (not alarming). */
export function LowConfidenceHint() {
  return (
    <p className="flex items-start gap-2 text-small text-muted">
      <Info className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      This answer may be incomplete. Check the sources, or ask the question in a
      different way.
    </p>
  );
}

/** Task 8.1: a tool marked "needs confirmation" waits for the person's Allow or Cancel. */
export function ConfirmToolCard({
  tool,
  onAnswer,
}: {
  tool: ToolConfirmation;
  onAnswer?: (callId: string, allow: boolean) => Promise<void>;
}) {
  const [sending, setSending] = useState(false);
  const details = Object.entries(tool.args);

  async function answer(allow: boolean) {
    if (!onAnswer) return;
    setSending(true);
    try {
      await onAnswer(tool.call_id, allow);
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="flex items-start gap-3 rounded-card border border-border bg-surface-raised p-3">
      <Wrench
        className="mt-0.5 size-4 shrink-0 text-muted"
        aria-hidden="true"
      />
      <div className="flex min-w-0 flex-1 flex-col gap-2">
        <p className="font-medium">This step needs your confirmation</p>
        <p className="break-all text-small">Tool: {tool.name}</p>
        {details.map(([key, value]) => (
          <p key={key} className="break-all text-small text-muted">
            {key}: {typeof value === "string" ? value : JSON.stringify(value)}
          </p>
        ))}
        <div className="flex gap-2">
          <Button
            size="sm"
            loading={sending}
            disabled={sending || !onAnswer}
            onClick={() => void answer(true)}
          >
            Allow
          </Button>
          <Button
            size="sm"
            variant="secondary"
            disabled={sending || !onAnswer}
            onClick={() => void answer(false)}
          >
            Cancel
          </Button>
        </div>
      </div>
    </div>
  );
}

/** The offer to talk to a person (tasks 10.2 and 10.4): shown under an answer when a
 *  trigger fires (§15.2). Accepting asks for a person, or shows the "leave a message"
 *  form when nobody can join. */
export function OfferHumanCard({ onAccept }: { onAccept?: () => void }) {
  return (
    <div className="flex items-start gap-3 rounded-card border border-border bg-surface-raised p-3">
      <UserRound
        className="mt-0.5 size-4 shrink-0 text-muted"
        aria-hidden="true"
      />
      <div className="flex flex-col gap-2">
        <p className="font-medium">Would you like to talk to a person?</p>
        {onAccept ? (
          <Button
            size="sm"
            variant="secondary"
            className="self-start"
            onClick={onAccept}
          >
            Talk to a person
          </Button>
        ) : (
          <p className="text-small text-muted">
            Talking to a person isn’t set up here yet. Your administrator can
            help in the meantime.
          </p>
        )}
      </div>
    </div>
  );
}

// --- Feedback -----------------------------------------------------------------------------

const REASONS = [
  "The answer is wrong",
  "It didn't answer my question",
  "The sources don't support it",
  "It is out of date",
  "Something else",
];

export function FeedbackDialog({
  open,
  onOpenChange,
  onSend,
  container,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSend: (note: string) => Promise<void>;
  container?: HTMLElement | null;
}) {
  const [reason, setReason] = useState<string | null>(null);
  const [details, setDetails] = useState("");
  const [busy, setBusy] = useState(false);

  async function send() {
    setBusy(true);
    try {
      await onSend(
        [reason, details.trim()].filter(Boolean).join(": ").slice(0, 1000),
      );
      setReason(null);
      setDetails("");
      onOpenChange(false);
    } catch {
      // the request helper already showed the error
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent container={container}>
        <DialogHeader>
          <DialogTitle>What was wrong with this answer?</DialogTitle>
          <DialogDescription>
            Optional. It helps your administrator improve the answers.
          </DialogDescription>
        </DialogHeader>
        <fieldset className="flex flex-col gap-2">
          <legend className="sr-only">Reason</legend>
          {REASONS.map((text) => (
            <label
              key={text}
              className="flex cursor-pointer items-center gap-2 rounded-control px-1 py-1 hover:bg-surface-hover"
            >
              <input
                type="radio"
                name="feedback-reason"
                value={text}
                checked={reason === text}
                onChange={() => setReason(text)}
                className="size-4 accent-[var(--accent)]"
              />
              {text}
            </label>
          ))}
        </fieldset>
        <div className="mt-4 flex flex-col gap-1.5">
          <Label htmlFor="feedback-details">Anything else? (optional)</Label>
          <Textarea
            id="feedback-details"
            maxLength={900}
            value={details}
            onChange={(event) => setDetails(event.target.value)}
          />
        </div>
        <DialogFooter>
          <Button variant="secondary" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button loading={busy} onClick={send}>
            Send feedback
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

// --- Messages -----------------------------------------------------------------------------

export interface MessageViewProps {
  message: ChatMessage;
  /** The last answer (only it can be regenerated). */
  isLastAnswer: boolean;
  /** The person's last question, and it may be edited now (no answer being written,
   *  nobody from support involved). */
  canEdit?: boolean;
  running: boolean;
  onOpenCitation: (citation: Citation) => void;
  onRegenerate: () => void;
  /** Give the last question new text and answer it again. */
  onEdit?: (text: string) => void;
  onFeedback: (
    messageId: string,
    value: 1 | -1,
    note?: string,
  ) => Promise<void>;
  onRequestHuman?: () => void;
  /** Allow or cancel a tool waiting for the person. */
  onAnswerTool?: (callId: string, allow: boolean) => Promise<void>;
  isAdmin?: boolean;
  conversationId?: string | null;
  onSourceActionUpdate?: (card: SourceActionCard) => void;
  /** Close the "Search a website" card (pilot 2026-12-24). */
  onCloseSearchOffer?: () => void;
  onAskAboutAttachments?: (response: AttachmentChoiceResponse) => Promise<void>;
  onRemoveFile?: (fileId: string) => Promise<void>;
  onRetrySourceUpload?: (actionId: string) => void;
  sourceUploadProgress?: Record<string, number>;
  container?: HTMLElement | null;
}

export function MessageView(props: MessageViewProps) {
  const { message } = props;
  if (message.sourceAction && props.isAdmin && props.onSourceActionUpdate)
    return (
      <SourceActionView
        card={message.sourceAction}
        conversationId={props.conversationId ?? null}
        onUpdate={props.onSourceActionUpdate}
        onRetryUpload={props.onRetrySourceUpload}
        uploadProgress={props.sourceUploadProgress}
        onAskAboutAttachments={props.onAskAboutAttachments}
      />
    );
  if (message.role === "agent") return <AgentMessage message={message} />;
  if (message.role === "user") return <QuestionView {...props} />;
  return <AnswerView {...props} />;
}

/** The person's question; the last one can be edited and answered again. */
function QuestionView({
  message,
  canEdit,
  onEdit,
  onRemoveFile,
  container,
}: MessageViewProps) {
  const [editing, setEditing] = useState(false);
  // An answer started meanwhile, or a person joined: the edit box closes.
  const open = editing && Boolean(canEdit);
  const [draft, setDraft] = useState(message.text);
  const box = useRef<HTMLTextAreaElement>(null);
  const changed = draft.trim() !== "" && draft.trim() !== message.text.trim();

  useEffect(() => {
    if (!open) return;
    const field = box.current;
    field?.focus();
    field?.setSelectionRange(field.value.length, field.value.length);
  }, [open]);

  function start() {
    setDraft(message.text);
    setEditing(true);
  }

  function save() {
    if (!changed || !onEdit) return;
    setEditing(false);
    onEdit(draft.trim());
  }

  function keys(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Escape") {
      event.preventDefault();
      setEditing(false);
    } else if (
      event.key === "Enter" &&
      !event.shiftKey &&
      !event.nativeEvent.isComposing
    ) {
      event.preventDefault();
      save();
    }
  }

  return (
    <div className="flex flex-col items-end gap-2">
      <FileChips files={message.files} onRemove={onRemoveFile} />
      {open ? (
        <form
          className="flex w-full max-w-[85%] flex-col gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            save();
          }}
        >
          <Label htmlFor={`edit-${message.id}`} className="sr-only">
            Edit your question
          </Label>
          <Textarea
            id={`edit-${message.id}`}
            ref={box}
            value={draft}
            rows={Math.min(8, Math.max(2, draft.split("\n").length))}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={keys}
          />
          <div className="flex justify-end gap-2">
            <Button
              type="button"
              size="sm"
              variant="secondary"
              onClick={() => setEditing(false)}
            >
              Cancel
            </Button>
            <Button type="submit" size="sm" disabled={!changed}>
              Save and ask again
            </Button>
          </div>
          <p className="text-small text-muted">
            The answer below is replaced by a new one.
            {message.files.length > 0 && " The files stay attached."}
          </p>
        </form>
      ) : (
        <>
          <div className="max-w-[85%] rounded-card border border-border bg-surface-raised px-4 py-2 whitespace-pre-wrap break-words">
            {message.text}
          </div>
          {canEdit && onEdit && (
            <div className="-mr-2 flex items-center">
              <IconAction
                label="Edit the question"
                onClick={start}
                container={container}
              >
                <Pencil aria-hidden="true" />
              </IconAction>
            </div>
          )}
        </>
      )}
    </div>
  );
}

/** A reply from a person in support: their name, then their words (plain text). */
function AgentMessage({ message }: { message: ChatMessage }) {
  const name = message.authorName ?? "Support";
  return (
    <div className="flex flex-col gap-1" data-testid="agent-message">
      <p className="flex items-center gap-1.5 text-small font-medium text-muted">
        <UserRound className="size-4" aria-hidden="true" />
        {name}
      </p>
      <div className="whitespace-pre-wrap break-words">{message.text}</div>
    </div>
  );
}

function AnswerView({
  message,
  isLastAnswer,
  running,
  onOpenCitation,
  onRegenerate,
  onFeedback,
  onRequestHuman,
  onAnswerTool,
  container,
  conversationId,
  onCloseSearchOffer,
}: MessageViewProps) {
  const [askingWhy, setAskingWhy] = useState(false);
  const [copied, setCopied] = useState(false);
  const streaming = message.status === "streaming";
  const finished = message.status === "done" || message.status === "stopped";
  const saved = !message.id.startsWith("local-");

  async function copy() {
    try {
      await navigator.clipboard.writeText(message.text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      toast.error("Copying didn't work. Select the text and copy it instead.");
    }
  }

  async function thumbsUp() {
    await onFeedback(message.id, 1).catch(() => undefined);
  }

  return (
    <div className="flex flex-col gap-2" aria-busy={streaming || undefined}>
      {message.text ? (
        <AnswerText
          text={message.text}
          citations={message.citations}
          onOpenCitation={onOpenCitation}
          container={container}
        />
      ) : null}
      {streaming && (message.statusText || !message.text) && (
        <p
          className="flex items-center gap-2 text-small text-muted"
          role="status"
        >
          <Loader2 className="size-4 animate-spin" aria-hidden="true" />
          {message.statusText ?? "Reading your question…"}
        </p>
      )}
      {message.status === "stopped" && (
        <p className="text-small text-muted">You stopped this answer.</p>
      )}
      {message.status === "error" && (
        <div className="flex flex-wrap items-center gap-3" role="alert">
          <p className="text-small text-danger-text">{message.error}</p>
          {isLastAnswer && !running && (
            <Button size="sm" variant="secondary" onClick={onRegenerate}>
              Try again
            </Button>
          )}
        </div>
      )}
      {message.confirmTool && (
        <ConfirmToolCard tool={message.confirmTool} onAnswer={onAnswerTool} />
      )}
      {finished && message.lowConfidence && <LowConfidenceHint />}
      {message.offerHuman && <OfferHumanCard onAccept={onRequestHuman} />}
      {message.searchOffer &&
        message.status !== "streaming" &&
        conversationId &&
        onCloseSearchOffer && (
          <SearchOfferCard
            key={message.searchOffer.offer_id}
            offer={message.searchOffer}
            conversationId={conversationId}
            onClose={onCloseSearchOffer}
          />
        )}
      {finished && saved && (
        <div className="-ml-2 flex items-center gap-0.5">
          <IconAction
            label={copied ? "Copied" : "Copy the answer"}
            onClick={copy}
            container={container}
          >
            {copied ? (
              <Check aria-hidden="true" />
            ) : (
              <Copy aria-hidden="true" />
            )}
          </IconAction>
          {isLastAnswer && (
            <IconAction
              label="Write the answer again"
              onClick={onRegenerate}
              disabled={running}
              container={container}
            >
              <RotateCcw aria-hidden="true" />
            </IconAction>
          )}
          <IconAction
            label="Good answer"
            pressed={message.feedback === 1}
            onClick={thumbsUp}
            container={container}
          >
            <ThumbsUp aria-hidden="true" />
          </IconAction>
          <IconAction
            label="Bad answer"
            pressed={message.feedback === -1}
            onClick={() => setAskingWhy(true)}
            container={container}
          >
            <ThumbsDown aria-hidden="true" />
          </IconAction>
          <FeedbackDialog
            open={askingWhy}
            onOpenChange={setAskingWhy}
            onSend={(note) => onFeedback(message.id, -1, note)}
            container={container}
          />
        </div>
      )}
    </div>
  );
}
