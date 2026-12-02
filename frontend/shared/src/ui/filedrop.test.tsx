import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { FileDrop } from "./layout";

describe("FileDrop with folders", () => {
  it("offers Choose folder and delivers each file with its path in the folder", () => {
    const onEntries = vi.fn();
    render(<FileDrop onFiles={vi.fn()} onEntries={onEntries} />);
    expect(screen.getByRole("button", { name: "Choose folder" })).toBeTruthy();
    const input = screen.getByTestId("choose-folder");
    expect(input.hasAttribute("webkitdirectory")).toBe(true);
    const file = new File(["x"], "budget.md");
    Object.defineProperty(file, "webkitRelativePath", {
      value: "company/Finance/budget.md",
    });
    fireEvent.change(input, { target: { files: [file] } });
    expect(onEntries).toHaveBeenCalledWith([
      { file, path: "company/Finance/budget.md" },
    ]);
  });

  it("without onEntries it stays a plain file picker", () => {
    render(<FileDrop onFiles={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "Choose folder" })).toBeNull();
  });
});
