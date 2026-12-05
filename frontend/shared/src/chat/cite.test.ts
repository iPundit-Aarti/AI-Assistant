import { describe, expect, it } from "vitest";

import { citationNumber, markCitations } from "./cite";

describe("markCitations", () => {
  it("turns known citation numbers into links the renderer shows as chips", () => {
    expect(markCitations("You get 20 days [1]. Ask HR [2].", [1, 2])).toBe(
      "You get 20 days [1](#cite-1). Ask HR [2](#cite-2).",
    );
  });

  it("leaves numbers without a source as written (they may be part of the text)", () => {
    expect(markCitations("See item [3] in the list [1].", [1])).toBe(
      "See item [3] in the list [1](#cite-1).",
    );
  });

  it("never changes code", () => {
    const text = "Use `arr[1]` here [1].\n\n```\nx = arr[1]\n```\nDone [1].";
    expect(markCitations(text, [1])).toBe(
      "Use `arr[1]` here [1](#cite-1).\n\n```\nx = arr[1]\n```\nDone [1](#cite-1).",
    );
  });

  it("leaves markdown links alone", () => {
    expect(markCitations("[1](https://example.com) and [1]", [1])).toBe(
      "[1](https://example.com) and [1](#cite-1)",
    );
  });
});

describe("citationNumber", () => {
  it("reads the number of a citation link", () => {
    expect(citationNumber("#cite-12")).toBe(12);
    expect(citationNumber("https://example.com/#cite-1")).toBeNull();
    expect(citationNumber(undefined)).toBeNull();
  });
});
