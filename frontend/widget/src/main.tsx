/*
 * The widget script (`/widget/lumen.js`): defines <lumen-chat> once, however many times
 * the script is included.
 */
import { LumenChatElement } from "./element";

if (!customElements.get("lumen-chat")) {
  customElements.define("lumen-chat", LumenChatElement);
}

declare global {
  interface HTMLElementTagNameMap {
    "lumen-chat": LumenChatElement;
  }
}
