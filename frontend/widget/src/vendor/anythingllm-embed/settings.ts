// Ported from Mintplex-Labs/anythingllm-embed @ 6bedf1bda6f32d4232e4864e02db187ae96a0c60
//   src/hooks/useScriptAttributes.js and src/App.jsx (position and window size).
// Original: Copyright (c) Mintplex Labs Inc., MIT License (see LICENSE in this folder).
// Changes: TypeScript; options come from the <lumen-chat> element's attributes instead of
// the script tag's data-*; only the options Lumen uses (no prompt/model/temperature
// overrides, no sponsor link, no brand image); its API settings are replaced by
// `widget-id` and `token-url` (sign-in, task 7.2); `mode` added (bubble, inline, panel).

export type Mode = "bubble" | "inline" | "panel";
export type Position =
  "bottom-right" | "bottom-left" | "top-right" | "top-left";
export type ChatIcon =
  "plus" | "chatBubble" | "support" | "search2" | "search" | "magic";

export interface WidgetSettings {
  widgetId: string | null;
  tokenUrl: string | null;
  mode: Mode;
  position: Position;
  chatIcon: ChatIcon;
  /** The open button's colour; any CSS colour. Empty: the accent colour. */
  buttonColor: string;
  windowWidth: string;
  windowHeight: string;
  /** "on": open the chat when the page loads. */
  openOnLoad: boolean;
}

/** The element's attributes, in the order they are read. */
export const ATTRIBUTES = [
  "widget-id",
  "token-url",
  "mode",
  "position",
  "chat-icon",
  "button-color",
  "window-width",
  "window-height",
  "open-on-load",
] as const;

export const DEFAULT_SETTINGS: WidgetSettings = {
  widgetId: null,
  tokenUrl: null,
  mode: "bubble",
  position: "bottom-right",
  chatIcon: "chatBubble",
  buttonColor: "",
  windowWidth: "400px",
  windowHeight: "700px",
  openOnLoad: false,
};

const MODES: readonly Mode[] = ["bubble", "inline", "panel"];
const POSITIONS: readonly Position[] = [
  "bottom-right",
  "bottom-left",
  "top-right",
  "top-left",
];
const ICONS: readonly ChatIcon[] = [
  "plus",
  "chatBubble",
  "support",
  "search2",
  "search",
  "magic",
];
// A CSS length the window can use: a number with px, rem, em, vh, vw or %.
const LENGTH = /^\d+(\.\d+)?(px|rem|em|vh|vw|%)$/;
// A colour without anything that could end the declaration ( ; { } ).
const COLOR = /^[#a-zA-Z0-9(),.%\s-]{1,40}$/;

function oneOf<T extends string>(
  value: string | null,
  allowed: readonly T[],
  fallback: T,
): T {
  return allowed.includes(value as T) ? (value as T) : fallback;
}

/** The settings from the element's attributes; invalid values fall back to the defaults. */
export function readSettings(
  attribute: (name: string) => string | null,
): WidgetSettings {
  const length = (name: string, fallback: string) => {
    const value = attribute(name)?.trim() ?? "";
    return LENGTH.test(value) ? value : fallback;
  };
  const color = attribute("button-color")?.trim() ?? "";
  return {
    widgetId: attribute("widget-id") || null,
    tokenUrl: attribute("token-url") || null,
    mode: oneOf(attribute("mode"), MODES, DEFAULT_SETTINGS.mode),
    position: oneOf(
      attribute("position"),
      POSITIONS,
      DEFAULT_SETTINGS.position,
    ),
    chatIcon: oneOf(attribute("chat-icon"), ICONS, DEFAULT_SETTINGS.chatIcon),
    buttonColor: COLOR.test(color) ? color : DEFAULT_SETTINGS.buttonColor,
    windowWidth: length("window-width", DEFAULT_SETTINGS.windowWidth),
    windowHeight: length("window-height", DEFAULT_SETTINGS.windowHeight),
    openOnLoad: attribute("open-on-load") === "on",
  };
}

/** Where the open button and the chat window sit (fixed to the viewport). */
export const POSITION_CLASSES: Record<Position, string> = {
  "bottom-right": "bottom-0 right-0 mr-4 mb-4",
  "bottom-left": "bottom-0 left-0 ml-4 mb-4",
  "top-right": "top-0 right-0 mr-4 mt-4",
  "top-left": "top-0 left-0 ml-4 mt-4",
};
