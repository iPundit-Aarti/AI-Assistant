/*
 * The host page's calls (`element.open()`, `close()`, `send(text)`) reach the React
 * widget through this bridge. Calls made before the widget is ready (signed in, chat
 * shown) wait and are delivered in order.
 */
import type { PageContext } from "@lumen/shared";

/** Host page calls, plus "new" from the widget's own New chat button. */
export type Call = "open" | "close" | "send" | "new";
type Handler = (text?: string) => void;

const MAX_PAGE = 200;
const MAX_RECORD_ID = 100;

export class Bridge {
  /** What the host page says the person is looking at (`setContext`). */
  context: PageContext | null = null;
  private readonly handlers = new Map<Call, Handler>();
  private queued: [Call, string | undefined][] = [];

  call(name: Call, text?: string): void {
    const handler = this.handlers.get(name);
    if (handler) handler(text);
    else this.queued.push([name, text]);
  }

  /** Handle `name` calls (earlier ones first); returns a function that stops it. */
  handle(name: Call, handler: Handler): () => void {
    this.handlers.set(name, handler);
    const waiting = this.queued.filter(([call]) => call === name);
    this.queued = this.queued.filter(([call]) => call !== name);
    for (const [, text] of waiting) handler(text);
    return () => {
      if (this.handlers.get(name) === handler) this.handlers.delete(name);
    };
  }
}

function text(value: unknown, max: number): string | null {
  return typeof value === "string" && value.trim()
    ? value.trim().slice(0, max)
    : null;
}

/**
 * The page and record ID from `setContext`, shortened to what Lumen accepts; anything
 * else is dropped. It only helps the search: roles and groups never come from the page.
 */
export function cleanContext(context: unknown): PageContext | null {
  if (!context || typeof context !== "object") return null;
  const { page, recordId } = context as Record<string, unknown>;
  const cleaned = {
    page: text(page, MAX_PAGE),
    recordId: text(recordId, MAX_RECORD_ID),
  };
  return cleaned.page || cleaned.recordId ? cleaned : null;
}
