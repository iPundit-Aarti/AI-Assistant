import { describe, expect, it } from "vitest";

import { jsonText, memoryCategoryLabel } from "./me";

// Task 9.1: the person's settings page.
describe("memoryCategoryLabel", () => {
  it("names the two categories in plain words", () => {
    expect(memoryCategoryLabel("preferences")).toBe("Preference");
    expect(memoryCategoryLabel("work_context")).toBe("Work context");
    expect(memoryCategoryLabel("other")).toBe("other");
  });
});

describe("jsonText", () => {
  it("pretty-prints the export", () => {
    expect(jsonText({ a: [1] })).toBe('{\n  "a": [\n    1\n  ]\n}');
  });
});
