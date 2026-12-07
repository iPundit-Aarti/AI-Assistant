import { describe, expect, it } from "vitest";

import { embedCode } from "./embed";

// Task 7.3: the embed code shown on the portal's Widget page (DESIGN §16.1).
describe("embedCode", () => {
  const base = {
    lumenUrl: "https://lumen.example.com/",
    widgetId: "0193-abc",
    tokenUrl: "/api/lumen-token",
    mode: "bubble",
    position: "bottom-right",
  } as const;

  it("gives the script tag and the element with its options", () => {
    expect(embedCode(base)).toBe(
      [
        '<script src="https://lumen.example.com/widget/lumen.js" defer></script>',
        "<lumen-chat",
        '  widget-id="0193-abc"',
        '  token-url="/api/lumen-token"',
        '  mode="bubble"',
        '  position="bottom-right"></lumen-chat>',
      ].join("\n"),
    );
  });

  it("leaves out the token URL for anonymous widgets and the corner for inline", () => {
    const code = embedCode({ ...base, tokenUrl: "  ", mode: "inline" });
    expect(code).not.toContain("token-url");
    expect(code).not.toContain("position");
    expect(code).toContain('mode="inline"');
  });

  it("escapes what the admin types", () => {
    const code = embedCode({
      ...base,
      tokenUrl: '/token"><script>alert(1)</script>',
    });
    expect(code).not.toContain("<script>alert");
    expect(code).toContain("&quot;&gt;&lt;script&gt;");
  });
});
