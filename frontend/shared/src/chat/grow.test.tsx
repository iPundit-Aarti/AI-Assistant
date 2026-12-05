import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { GrowingTextarea } from "./grow";

// jsdom has no layout: the box gets its sizes as inline styles (jsdom's computed style
// reads them back), and its text height is faked.
const STYLE = {
  paddingTop: "6px",
  paddingBottom: "6px",
  borderTopWidth: "1px",
  borderBottomWidth: "1px",
  borderStyle: "solid",
  lineHeight: "24px",
};

function textHeight(px: number) {
  vi.spyOn(Element.prototype, "scrollHeight", "get").mockReturnValue(px);
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("GrowingTextarea", () => {
  it("is as tall as its text and doesn't scroll", () => {
    textHeight(36); // one line (24) + padding (12)
    render(
      <GrowingTextarea
        aria-label="Q"
        style={STYLE}
        value="Hi"
        onChange={() => {}}
      />,
    );
    const box = screen.getByLabelText("Q");
    expect(box.style.height).toBe("38px"); // + borders
    expect(box.style.overflowY).toBe("hidden");
    // No hidden copy is added to the page (it would take the host page's CSS).
    expect(document.body.querySelectorAll("textarea")).toHaveLength(1);
  });

  it("stops growing at maxRows, then scrolls", () => {
    textHeight(500);
    render(
      <GrowingTextarea
        aria-label="Q"
        style={STYLE}
        maxRows={8}
        value={"line\n".repeat(20)}
        onChange={() => {}}
      />,
    );
    const box = screen.getByLabelText("Q");
    expect(box.style.height).toBe(`${24 * 8 + 12 + 2}px`);
    expect(box.style.overflowY).toBe("auto");
  });

  it("passes the ref on", () => {
    textHeight(36);
    let node: HTMLElement | null = null;
    render(
      <GrowingTextarea
        aria-label="Q"
        ref={(n) => {
          node = n;
        }}
      />,
    );
    expect(node).toBe(screen.getByLabelText("Q"));
  });
});
