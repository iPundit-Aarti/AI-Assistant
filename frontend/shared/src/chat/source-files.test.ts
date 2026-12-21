import { describe, expect, it } from "vitest";

import { selectSourceFiles } from "./source-files";

describe("selectSourceFiles", () => {
  it("limits a source selection to ten files", () => {
    const files = Array.from(
      { length: 12 },
      (_, index) => new File(["content"], `file-${index}.txt`),
    );

    const selection = selectSourceFiles(files);

    expect(selection.files).toHaveLength(10);
    expect(selection.rejected).toBe(2);
  });

  it("does not allow a pending action to exceed ten files", () => {
    const files = Array.from(
      { length: 4 },
      (_, index) => new File(["content"], `file-${index}.txt`),
    );

    const selection = selectSourceFiles(files, 8);

    expect(selection.files).toHaveLength(2);
    expect(selection.rejected).toBe(2);
  });
});
