/*
 * Citations (DESIGN §17.2): small numbered chips in the answer. Hovering or focusing one
 * shows a card (title, source icon, updated date, the matching passage); clicking opens
 * the source panel beside the conversation with the whole passage and "Open in source".
 * Passages are read from `GET /api/citations/{chunk_id}`, which checks access again.
 */
import {
  BookOpen,
  Database,
  ExternalLink,
  FileText,
  FolderOpen,
  Globe,
  Paperclip,
  Share2,
  SquareKanban,
  X,
} from "lucide-react";
import { type ReactNode, useEffect, useRef, useState } from "react";

import { ApiError } from "../api";
import {
  Button,
  HoverCard,
  HoverCardContent,
  HoverCardTrigger,
  Skeleton,
  cn,
  focusRing,
} from "../ui";
import { type CitationPreview, getCitation } from "./client";
import type { Citation } from "./state";

// --- Loading a passage --------------------------------------------------------------------

const KEEP_MS = 60_000; // previews are read again after a minute (access may change)
const cache = new Map<
  string,
  { at: number; preview: Promise<CitationPreview> }
>();

function loadPreview(chunkId: string): Promise<CitationPreview> {
  const cached = cache.get(chunkId);
  if (cached && Date.now() - cached.at < KEEP_MS) return cached.preview;
  const preview = getCitation(chunkId);
  cache.set(chunkId, { at: Date.now(), preview });
  preview.catch(() => cache.delete(chunkId));
  return preview;
}

type PreviewState =
  | { status: "loading" }
  | { status: "ready"; preview: CitationPreview }
  | { status: "failed"; message: string };

/** The passage of `chunkId` once `enabled` (null: not asked for yet). */
export function useCitationPreview(
  chunkId: string,
  enabled: boolean,
): PreviewState | null {
  const [result, setResult] = useState<{
    chunkId: string;
    state: PreviewState;
  } | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let current = true;
    loadPreview(chunkId).then(
      (preview) => {
        if (current)
          setResult({ chunkId, state: { status: "ready", preview } });
      },
      (error: unknown) => {
        if (current)
          setResult({
            chunkId,
            state: {
              status: "failed",
              message:
                error instanceof ApiError && error.status === 404
                  ? "This source isn't available to you any more."
                  : "The source couldn't be loaded. Try again.",
            },
          });
      },
    );
    return () => {
      current = false;
    };
  }, [chunkId, enabled]);
  if (!enabled) return null;
  return result?.chunkId === chunkId ? result.state : { status: "loading" };
}

// --- Small parts --------------------------------------------------------------------------

const SOURCE_ICONS: Record<string, typeof FileText> = {
  upload: FileText,
  file_server: FolderOpen,
  website: Globe,
  sql_database: Database,
  confluence: BookOpen,
  jira: SquareKanban,
  sharepoint: Share2,
  onedrive: Share2,
};

/** A web page or search snippet read for this answer only (pilot parts C2, C3): it has no
 * stored passage, so its chip opens the page instead of the source panel. */
export function isWebOrigin(origin?: string | null): boolean {
  return origin === "web_page" || origin === "web_snippet";
}

/** The icon of a source type (a chat file shows a paperclip). */
export function SourceIcon({
  type,
  origin,
  className,
}: {
  type?: string | null;
  origin?: string | null;
  className?: string;
}) {
  const Icon =
    origin === "chat_file"
      ? Paperclip
      : isWebOrigin(origin)
        ? Globe
        : ((type ? SOURCE_ICONS[type] : undefined) ?? FileText);
  return (
    <Icon className={cn("size-4 shrink-0", className)} aria-hidden="true" />
  );
}

const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });

/** "Updated 2 Nov 2026" (or "Added …" for a chat file). */
function updatedText(preview: CitationPreview): string | null {
  if (!preview.updated_at) return null;
  const date = dateFormat.format(new Date(preview.updated_at));
  return preview.origin === "chat_file" ? `Added ${date}` : `Updated ${date}`;
}

function sourceLine(preview: CitationPreview): string {
  const parts = [
    preview.origin === "chat_file"
      ? "File in this chat"
      : (preview.source_name ?? undefined),
    updatedText(preview) ?? undefined,
  ];
  return parts.filter(Boolean).join(" · ");
}

const PASSAGE_PREVIEW = 360;

function shorten(text: string, size: number): string {
  return text.length > size ? `${text.slice(0, size).trimEnd()}…` : text;
}

// --- Citation chip with hover card ----------------------------------------------------------

export interface CitationChipProps {
  citation: Citation;
  onOpen: (citation: Citation) => void;
  /** Where floating parts render (the widget's shadow root). */
  container?: HTMLElement | null;
}

/** `[1]` in an answer: a preview on hover or focus, the source panel on click. */
export function CitationChip({
  citation,
  onOpen,
  container,
}: CitationChipProps) {
  const [open, setOpen] = useState(false);
  const web = isWebOrigin(citation.origin);
  const state = useCitationPreview(citation.chunk_id, open && !web);
  return (
    <HoverCard
      open={open}
      onOpenChange={setOpen}
      openDelay={200}
      closeDelay={100}
    >
      <HoverCardTrigger asChild>
        <button
          type="button"
          onClick={() =>
            web && citation.url
              ? window.open(citation.url, "_blank", "noopener,noreferrer")
              : onOpen(citation)
          }
          aria-label={`Source ${citation.n}: ${citation.title}`}
          className={cn(
            "mx-0.5 inline-flex h-5 min-w-5 -translate-y-px items-center justify-center rounded-control border border-border bg-surface-sunken px-1 align-baseline text-small leading-none font-medium text-muted",
            "hover:border-accent hover:text-accent-text",
            focusRing,
          )}
        >
          {citation.n}
        </button>
      </HoverCardTrigger>
      <HoverCardContent
        container={container}
        role="dialog"
        aria-label={`Source ${citation.n}`}
      >
        <PreviewCard citation={citation} state={state} />
      </HoverCardContent>
    </HoverCard>
  );
}

function PreviewCard({
  citation,
  state,
}: {
  citation: Citation;
  state: PreviewState | null;
}) {
  const preview = state?.status === "ready" ? state.preview : null;
  const passage = preview?.text ?? citation.snippet;
  return (
    <div className="flex flex-col gap-2">
      <p className="flex items-start gap-2 font-medium">
        <SourceIcon
          type={preview?.source_type}
          origin={preview?.origin ?? citation.origin}
          className="mt-1 text-muted"
        />
        <span className="line-clamp-2">{preview?.title ?? citation.title}</span>
      </p>
      {preview && (
        <p className="text-small text-muted">{sourceLine(preview)}</p>
      )}
      {state?.status === "failed" ? (
        <p className="text-small text-muted">{state.message}</p>
      ) : passage ? (
        <p className="text-small whitespace-pre-line text-text">
          {shorten(passage, PASSAGE_PREVIEW)}
        </p>
      ) : (
        <div className="flex flex-col gap-1.5" aria-label="Loading the passage">
          <Skeleton className="h-3 w-full" />
          <Skeleton className="h-3 w-4/5" />
        </div>
      )}
      <p className="text-small text-muted">
        {isWebOrigin(citation.origin)
          ? citation.origin === "web_page"
            ? "Web page, read for this answer. Click the number to open it."
            : "Web search snippet. Click the number to open the page."
          : "Click the number to see the whole passage."}
      </p>
    </div>
  );
}

// --- Source panel -------------------------------------------------------------------------

export interface SourcePanelProps {
  citation: Citation;
  onClose: () => void;
  className?: string;
}

/** The whole cited passage beside the conversation, with a link to the source. */
export function SourcePanel({
  citation,
  onClose,
  className,
}: SourcePanelProps) {
  const state = useCitationPreview(citation.chunk_id, true);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.focus();
  }, [citation.chunk_id]);
  const preview = state?.status === "ready" ? state.preview : null;

  let body: ReactNode;
  if (state?.status === "failed") {
    body = <p className="text-muted">{state.message}</p>;
  } else if (!preview) {
    body = (
      <div className="flex flex-col gap-2" aria-label="Loading the passage">
        <Skeleton className="h-4 w-full" />
        <Skeleton className="h-4 w-full" />
        <Skeleton className="h-4 w-2/3" />
      </div>
    );
  } else {
    body = (
      <>
        {(preview.heading || preview.page) && (
          <p className="text-small text-muted">
            {[preview.heading, preview.page ? `Page ${preview.page}` : null]
              .filter(Boolean)
              .join(" · ")}
          </p>
        )}
        <blockquote className="border-l-2 border-accent pl-3 whitespace-pre-line">
          {preview.text}
        </blockquote>
        {preview.url && (
          <Button asChild variant="secondary" size="sm" className="self-start">
            <a href={preview.url} target="_blank" rel="noopener noreferrer">
              <ExternalLink aria-hidden="true" />
              Open in source
              <span className="sr-only">(opens in a new tab)</span>
            </a>
          </Button>
        )}
      </>
    );
  }

  return (
    <aside
      aria-label="Source"
      onKeyDown={(event) => {
        if (event.key === "Escape") onClose();
      }}
      className={cn(
        "flex min-h-0 flex-col gap-4 overflow-y-auto border-border bg-surface-raised p-4 animate-slide-in-right",
        className,
      )}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 flex-col gap-1">
          <p className="text-small text-muted">Source {citation.n}</p>
          <h2
            ref={heading}
            tabIndex={-1}
            className={cn(
              "flex items-start gap-2 text-heading font-semibold",
              focusRing,
            )}
          >
            <SourceIcon
              type={preview?.source_type}
              origin={preview?.origin ?? citation.origin}
              className="mt-1.5 text-muted"
            />
            <span className="min-w-0 break-words">
              {preview?.title ?? citation.title}
            </span>
          </h2>
          {preview && sourceLine(preview) && (
            <p className="text-small text-muted">{sourceLine(preview)}</p>
          )}
        </div>
        <Button
          variant="ghost"
          size="icon"
          onClick={onClose}
          aria-label="Close the source"
        >
          <X aria-hidden="true" />
        </Button>
      </div>
      {body}
    </aside>
  );
}
