import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { AnswerText } from "./messages";
import type { Citation } from "./state";

const LEAVE: Citation = {
  n: 1,
  chunk_id: "c1",
  document_id: "d1",
  title: "Leave policy",
  url: null,
  origin: "knowledge",
  snippet: "Employees get 20 days",
};

describe("AnswerText", () => {
  it("shows cited numbers as chips that open the source", async () => {
    const onOpen = vi.fn();
    render(
      <AnswerText
        text="You get **20 days** [1]. See also [2]."
        citations={[LEAVE]}
        onOpenCitation={onOpen}
      />,
    );
    expect(screen.getByText("20 days").tagName).toBe("STRONG");
    const chip = screen.getByRole("button", { name: "Source 1: Leave policy" });
    await userEvent.click(chip);
    expect(onOpen).toHaveBeenCalledWith(LEAVE);
    // [2] has no source: it stays text, not a chip
    expect(screen.queryByRole("button", { name: /Source 2/ })).toBeNull();
    expect(screen.getByText(/See also \[2\]/)).toBeTruthy();
  });

  it("opens other links in a new tab and never renders raw HTML", () => {
    render(
      <AnswerText
        text={
          'Read [the policy](https://intranet.example/leave). <img src=x onerror="alert(1)">'
        }
        citations={[]}
        onOpenCitation={() => undefined}
      />,
    );
    const link = screen.getByRole("link", { name: "the policy" });
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    expect(document.querySelector("img")).toBeNull();
  });
});
