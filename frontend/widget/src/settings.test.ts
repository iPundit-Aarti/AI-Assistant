import { describe, expect, it } from "vitest";

import {
  DEFAULT_SETTINGS,
  readSettings,
} from "./vendor/anythingllm-embed/settings";

function settingsOf(attributes: Record<string, string>) {
  return readSettings((name) => attributes[name] ?? null);
}

describe("readSettings", () => {
  it("uses the defaults without attributes (a bubble at the bottom right)", () => {
    expect(settingsOf({})).toEqual(DEFAULT_SETTINGS);
  });

  it("reads the element's attributes", () => {
    expect(
      settingsOf({
        "widget-id": "9b1c",
        "token-url": "/api/lumen-token",
        mode: "panel",
        position: "top-left",
        "chat-icon": "support",
        "button-color": "#c00",
        "window-width": "480px",
        "window-height": "80vh",
        "open-on-load": "on",
      }),
    ).toEqual({
      widgetId: "9b1c",
      tokenUrl: "/api/lumen-token",
      mode: "panel",
      position: "top-left",
      chatIcon: "support",
      buttonColor: "#c00",
      windowWidth: "480px",
      windowHeight: "80vh",
      openOnLoad: true,
    });
  });

  it("falls back to the defaults for values it doesn't know", () => {
    const settings = settingsOf({
      mode: "popup",
      position: "middle",
      "chat-icon": "rocket",
      "window-width": "100px; background: red",
      "button-color": "red; } * { display: none",
    });
    expect(settings.mode).toBe("bubble");
    expect(settings.position).toBe("bottom-right");
    expect(settings.chatIcon).toBe("chatBubble");
    expect(settings.windowWidth).toBe("400px");
    expect(settings.buttonColor).toBe("");
  });
});
