/* Page structure and uploads: PageHeader, Breadcrumbs, FileDrop. */
import { ChevronRight, Upload } from "lucide-react";
import { type DragEvent, type ReactNode, useRef, useState } from "react";

import { Button } from "./button";
import { cn, focusRing } from "./cn";

// --- Breadcrumbs ------------------------------------------------------------------------

export interface Crumb {
  label: string;
  /** Leave out for the current page (the last crumb). */
  href?: string;
}

export function Breadcrumbs({
  items,
  className,
}: {
  items: Crumb[];
  className?: string;
}) {
  return (
    <nav aria-label="Breadcrumb" className={className}>
      <ol className="flex flex-wrap items-center gap-1 text-small text-muted">
        {items.map((item, index) => {
          const last = index === items.length - 1;
          return (
            <li
              key={`${item.label}-${index}`}
              className="flex items-center gap-1"
            >
              {last || !item.href ? (
                <span
                  aria-current={last ? "page" : undefined}
                  className={cn(last && "text-text")}
                >
                  {item.label}
                </span>
              ) : (
                <a
                  href={item.href}
                  className={cn(
                    "rounded-control hover:text-text hover:underline",
                    focusRing,
                  )}
                >
                  {item.label}
                </a>
              )}
              {!last && (
                <ChevronRight className="size-3.5" aria-hidden="true" />
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}

// --- PageHeader -------------------------------------------------------------------------

export interface PageHeaderProps {
  /** The page's one main heading (h1). */
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  breadcrumbs?: ReactNode;
  className?: string;
}

export function PageHeader({
  title,
  description,
  actions,
  breadcrumbs,
  className,
}: PageHeaderProps) {
  return (
    <header
      className={cn(
        "flex flex-col gap-2 border-b border-border pb-4",
        className,
      )}
    >
      {breadcrumbs}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="flex flex-col gap-1">
          <h1 className="text-title font-semibold">{title}</h1>
          {description && <p className="text-muted">{description}</p>}
        </div>
        {actions && <div className="flex gap-2">{actions}</div>}
      </div>
    </header>
  );
}

// --- FileDrop ---------------------------------------------------------------------------

export interface FileDropProps {
  onFiles: (files: File[]) => void;
  /** File types and size limit in plain words ("PDF, Word or Excel, up to 100 MB"). */
  hint?: string;
  accept?: string;
  multiple?: boolean;
  disabled?: boolean;
  className?: string;
}

/** Drop files here or choose them with the button (keyboard users use the button). */
export function FileDrop({
  onFiles,
  hint,
  accept,
  multiple = true,
  disabled = false,
  className,
}: FileDropProps) {
  const input = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragging(false);
    if (!disabled) onFiles(Array.from(event.dataTransfer.files));
  }

  return (
    <div
      data-testid="file-drop"
      onDragOver={(event) => {
        event.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={handleDrop}
      className={cn(
        "flex flex-col items-center gap-2 rounded-card border border-dashed border-border-control px-6 py-8 text-center transition-colors",
        dragging && "border-accent bg-accent-subtle",
        disabled && "opacity-50",
        className,
      )}
    >
      <Upload className="size-5 text-muted" aria-hidden="true" />
      <p className="text-body">Drop files here, or</p>
      <Button
        variant="secondary"
        size="sm"
        disabled={disabled}
        onClick={() => input.current?.click()}
      >
        Choose files
      </Button>
      {hint && <p className="text-small text-muted">{hint}</p>}
      <input
        ref={input}
        type="file"
        className="sr-only"
        tabIndex={-1}
        aria-hidden="true"
        accept={accept}
        multiple={multiple}
        disabled={disabled}
        onChange={(event) => {
          onFiles(Array.from(event.target.files ?? []));
          event.target.value = "";
        }}
      />
    </div>
  );
}
