import { describe, expect, it } from "vitest";

import { relativePaths } from "./UploadPanel";

const entry = (path: string) => ({
  file: new File(["x"], path.split("/").pop() ?? path),
  path,
});

describe("uploaded paths", () => {
  it("puts one chosen folder's contents at the top of the source", () => {
    const paths = relativePaths([
      entry("company-files/Finance/budget.md"),
      entry("company-files/notes.md"),
    ]);
    expect(paths.map((p) => p.path)).toEqual(["Finance/budget.md", "notes.md"]);
  });

  it("keeps the names of several folders, and loose files as they are", () => {
    expect(
      relativePaths([entry("A/x.md"), entry("B/y.md")]).map((p) => p.path),
    ).toEqual(["A/x.md", "B/y.md"]);
    expect(
      relativePaths([entry("x.md"), entry("y.md")]).map((p) => p.path),
    ).toEqual(["x.md", "y.md"]);
  });
});
