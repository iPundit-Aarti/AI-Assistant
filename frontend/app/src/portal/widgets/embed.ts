// The embed code for a widget (task 7.3, DESIGN §16.1): the script tag and the
// <lumen-chat> element with the chosen options, ready to paste into the host app's page.

export type EmbedMode = "bubble" | "inline" | "panel";
export type EmbedPosition =
  "bottom-right" | "bottom-left" | "top-right" | "top-left";

export interface EmbedOptions {
  /** Lumen's address, e.g. https://lumen.example.com (no trailing slash needed). */
  lumenUrl: string;
  widgetId: string;
  /** The host app's own endpoint that returns {"token": …}; empty for anonymous only. */
  tokenUrl: string;
  mode: EmbedMode;
  position: EmbedPosition;
}

/** An attribute value with the characters that could end it escaped. */
function attribute(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll('"', "&quot;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

/** The HTML to paste into the host page. */
export function embedCode(options: EmbedOptions): string {
  const lumen = options.lumenUrl.replace(/\/+$/, "");
  const lines = [`  widget-id="${attribute(options.widgetId)}"`];
  const tokenUrl = options.tokenUrl.trim();
  if (tokenUrl) lines.push(`  token-url="${attribute(tokenUrl)}"`);
  lines.push(`  mode="${options.mode}"`);
  // Inline mode sits where the element is placed: no corner to choose.
  if (options.mode !== "inline") lines.push(`  position="${options.position}"`);
  return [
    `<script src="${attribute(lumen)}/widget/lumen.js" defer></script>`,
    "<lumen-chat",
    `${lines.join("\n")}></lumen-chat>`,
  ].join("\n");
}
