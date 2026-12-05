/*
 * <lumen-chat> (task 7.1, DESIGN §16.1, §16.3): a custom element with a Shadow DOM. The
 * widget's stylesheet goes inside the shadow root, so the host page's CSS doesn't reach
 * in and the widget's doesn't leak out.
 *
 * Host page API: open(), close(), send(text), setContext({page, recordId}).
 * Events (bubbling out of the shadow root): lumen-open, lumen-close, lumen-handover.
 */
import { StrictMode } from "react";
import { type Root, createRoot } from "react-dom/client";

import { Bridge, cleanContext } from "./bridge";
import { shadowCss } from "./shadowCss";
import { ATTRIBUTES, readSettings } from "./vendor/anythingllm-embed/settings";
import { Widget } from "./Widget";
import css from "./widget.css?inline";

let stylesheet: string | null = null;

export class LumenChatElement extends HTMLElement {
  static observedAttributes = [...ATTRIBUTES];

  private readonly bridge = new Bridge();
  private root: Root | null = null;

  connectedCallback(): void {
    if (this.root) return;
    const shadow = this.shadowRoot ?? this.attachShadow({ mode: "open" });
    const style = document.createElement("style");
    style.textContent = stylesheet ??= shadowCss(css);
    const mount = document.createElement("div");
    mount.style.display = "contents";
    shadow.replaceChildren(style, mount);
    this.root = createRoot(mount);
    this.render();
  }

  disconnectedCallback(): void {
    // Moving the element fires disconnect then connect: unmount only if it stays out.
    queueMicrotask(() => {
      if (this.isConnected || !this.root) return;
      this.root.unmount();
      this.root = null;
    });
  }

  attributeChangedCallback(): void {
    if (this.root) this.render();
  }

  /** Open the chat window (bubble and panel modes). */
  open(): void {
    this.bridge.call("open");
  }

  /** Close the chat window (bubble and panel modes). */
  close(): void {
    this.bridge.call("close");
  }

  /** Open the chat and ask `text`, as if the person had typed it. */
  send(text: string): void {
    this.bridge.call("open");
    this.bridge.call("send", String(text));
  }

  /**
   * What the person is looking at in the host app (a page or form name, a record ID).
   * It helps the search find the right documents; it never grants access.
   */
  setContext(context: { page?: string; recordId?: string } | null): void {
    this.bridge.context = cleanContext(context);
  }

  private readonly emit = (name: string, detail?: unknown): void => {
    this.dispatchEvent(
      new CustomEvent(name, { detail, bubbles: true, composed: true }),
    );
  };

  private render(): void {
    const settings = readSettings((name) => this.getAttribute(name));
    this.root?.render(
      <StrictMode>
        <Widget settings={settings} bridge={this.bridge} emit={this.emit} />
      </StrictMode>,
    );
  }
}
