import { describe, expect, it } from "vitest";

import { basePathFrom } from "./basePath";

const PAGE = "https://portal.example.com/chatbot/portal/sources";

describe("the path Lumen is published under", () => {
  it("is empty at a site's root or without a <base>", () => {
    expect(basePathFrom(null, PAGE)).toBe("");
    expect(basePathFrom(undefined, PAGE)).toBe("");
    expect(basePathFrom("/", PAGE)).toBe("");
  });

  it("is the <base> path without its trailing slash", () => {
    expect(basePathFrom("/chatbot/", PAGE)).toBe("/chatbot");
    expect(basePathFrom("/apps/chatbot/", PAGE)).toBe("/apps/chatbot");
    expect(basePathFrom("https://portal.example.com/chatbot/", PAGE)).toBe(
      "/chatbot",
    );
  });
});
