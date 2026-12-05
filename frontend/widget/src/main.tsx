/*
 * The widget script (`/widget/lumen.js`): defines <lumen-chat> once, however many times
 * the script is included. Lumen's address is where this script came from (the host page
 * is another site, task 7.2).
 */
import { setApiBase } from "@lumen/shared";

import { LumenChatElement } from "./element";

const script = document.currentScript;
if (script instanceof HTMLScriptElement && script.src) {
  setApiBase(new URL(script.src).origin);
}

if (!customElements.get("lumen-chat")) {
  customElements.define("lumen-chat", LumenChatElement);
}

declare global {
  interface HTMLElementTagNameMap {
    "lumen-chat": LumenChatElement;
  }
}
