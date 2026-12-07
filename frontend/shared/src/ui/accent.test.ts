import { describe, expect, it } from "vitest";

import { accentStyle, contrastOn, isAccentColor, luminance } from "./accent";

// Task 7.3: the widget's accent colour, set in the portal.
describe("accentStyle", () => {
  it("turns one colour into the accent tokens", () => {
    const style = accentStyle("#B91C1C") as Record<string, string>;
    expect(style["--accent"]).toBe("#b91c1c");
    expect(style["--ring"]).toBe("#b91c1c");
    expect(style["--accent-contrast"]).toBe("white");
    expect(style["--accent-hover"]).toContain("#b91c1c");
    expect(style["--accent-subtle"]).toContain("#b91c1c");
    expect(style["--accent-text"]).toContain("#b91c1c");
  });

  it("keeps Lumen's default accent for a missing or unsafe colour", () => {
    for (const value of [
      null,
      undefined,
      "",
      "red",
      "#12345",
      "#123456; background: url(x)",
      "var(--x)",
    ])
      expect(accentStyle(value)).toEqual({});
  });

  it("puts black text on light accents and white text on dark ones", () => {
    expect(contrastOn("#fde047")).toBe("black"); // yellow
    expect(contrastOn("#ffffff")).toBe("black");
    expect(contrastOn("#0f766e")).toBe("white"); // Lumen's teal
    expect(contrastOn("#000000")).toBe("white");
  });

  it("measures luminance as WCAG does", () => {
    expect(luminance("#000000")).toBe(0);
    expect(luminance("#ffffff")).toBeCloseTo(1);
  });

  it("accepts only #rrggbb", () => {
    expect(isAccentColor("#0f766e")).toBe(true);
    expect(isAccentColor("#0F766E")).toBe(true);
    expect(isAccentColor("#0f766")).toBe(false);
    expect(isAccentColor(42)).toBe(false);
  });
});
