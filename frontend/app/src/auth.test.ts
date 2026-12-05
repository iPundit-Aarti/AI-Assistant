import { describe, expect, it } from "vitest";

import { safeRedirect } from "./auth";

describe("safeRedirect", () => {
  it("goes to the page that was asked for, inside Lumen", () => {
    expect(safeRedirect("/chat/123")).toBe("/chat/123");
    expect(safeRedirect("/portal/sources")).toBe("/portal/sources");
  });

  it("without one, goes to / (portal for admins, chat for everyone else)", () => {
    expect(safeRedirect(undefined)).toBe("/");
  });

  it("never goes to another site", () => {
    for (const target of [
      "https://evil.example",
      "//evil.example",
      "/\\evil",
    ]) {
      expect(safeRedirect(target)).toBe("/");
    }
  });
});
