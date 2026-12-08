import { describe, expect, it } from "vitest";

import { lumenBaseFrom } from "./base";

describe("Lumen's address from the widget script's URL", () => {
  it("is the origin when Lumen has its own site", () => {
    expect(lumenBaseFrom("https://lumen.example.com/widget/lumen.js")).toBe(
      "https://lumen.example.com",
    );
  });

  it("keeps the path when Lumen sits behind a portal's path", () => {
    expect(
      lumenBaseFrom("https://portal.example.com/chatbot/widget/lumen.js"),
    ).toBe("https://portal.example.com/chatbot");
    expect(
      lumenBaseFrom("https://portal.example.com/apps/chatbot/widget/lumen.js"),
    ).toBe("https://portal.example.com/apps/chatbot");
  });

  it("ignores a query or hash and keeps the port", () => {
    expect(
      lumenBaseFrom("https://10.0.0.5:8443/chatbot/widget/lumen.js?v=2#x"),
    ).toBe("https://10.0.0.5:8443/chatbot");
  });
});
