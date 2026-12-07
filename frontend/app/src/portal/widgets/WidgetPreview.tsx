// A live preview of the widget (task 7.3, DESIGN §17.3 Widget: "look (live preview)"):
// the chat window and its open button with the settings as they are typed, before
// saving. The colours come from the same accent tokens the widget uses (accentStyle).
import { accentStyle, cn } from "@lumen/shared";
import { ArrowUp, MessageCircle, SquarePen, X } from "lucide-react";

export interface PreviewSettings {
  accentColor: string | null;
  title: string;
  greeting: string;
  questions: string[];
  handover: boolean;
}

export function WidgetPreview({
  settings,
  className,
}: {
  settings: PreviewSettings;
  className?: string;
}) {
  return (
    <figure
      aria-labelledby="widget-preview-caption"
      data-testid="widget-preview"
      style={accentStyle(settings.accentColor)}
      className={cn("flex flex-col gap-3", className)}
    >
      <figcaption
        id="widget-preview-caption"
        className="text-small font-medium text-muted"
      >
        Preview: changes show here as you type, before you save
      </figcaption>
      <div
        aria-hidden="true"
        className="flex h-[26rem] flex-col overflow-hidden rounded-card border border-border bg-surface text-text shadow-popover"
      >
        <div className="flex items-center gap-1 border-b border-border bg-surface-raised py-1.5 pr-1.5 pl-4">
          <span className="min-w-0 flex-1 truncate text-body font-semibold">
            {settings.title}
          </span>
          <SquarePen className="m-2 size-4 text-muted" />
          <X className="m-2 size-4 text-muted" />
        </div>
        <div className="flex flex-1 flex-col justify-end gap-3 overflow-hidden p-4">
          <p>{settings.greeting}</p>
          {settings.questions.length > 0 && (
            <div className="flex flex-wrap gap-2">
              {settings.questions.map((question) => (
                <span
                  key={question}
                  className="rounded-control border border-border bg-accent-subtle px-3 py-1.5 text-small text-accent-text"
                >
                  {question}
                </span>
              ))}
            </div>
          )}
          {settings.handover && (
            <span className="text-small text-accent-text underline">
              Talk to a person
            </span>
          )}
        </div>
        <div className="flex items-end gap-2 border-t border-border bg-surface-raised p-3">
          <span className="flex-1 rounded-control border border-border-control bg-surface-raised px-3 py-2 text-muted">
            Ask a question
          </span>
          <span
            data-testid="widget-preview-send"
            className="flex size-9 items-center justify-center rounded-control bg-accent text-accent-contrast"
          >
            <ArrowUp className="size-4" />
          </span>
        </div>
      </div>
      <div className="flex justify-end">
        <span
          aria-hidden="true"
          data-testid="widget-preview-launcher"
          className="flex size-14 items-center justify-center rounded-full bg-accent text-accent-contrast shadow-popover"
        >
          <MessageCircle className="size-6" />
        </span>
      </div>
    </figure>
  );
}
