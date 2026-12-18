import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { Consent } from "./client";
import { ConsentCard } from "./consent";

// Task 9.1 (DESIGN §14.1): the memory consent card above the chat input.
const CONSENT: Consent = {
  available: true,
  policy_text: "The assistant can remember a few things.",
  policy_version: "2",
  preferences: false,
  work_context: false,
  needs_answer: true,
};

describe("ConsentCard", () => {
  it("shows the policy text with both switches off", () => {
    render(<ConsentCard consent={CONSENT} onSave={vi.fn()} />);
    expect(
      screen.getByText("The assistant can remember a few things."),
    ).toBeTruthy();
    for (const name of [
      "Remember my preferences",
      "Remember my work context",
    ]) {
      expect(
        screen.getByRole("switch", { name }).getAttribute("aria-checked"),
      ).toBe("false");
    }
    // The widget has no settings page: no link
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("saves both off as an answer", async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(<ConsentCard consent={CONSENT} onSave={onSave} />);
    await userEvent.click(
      screen.getByRole("button", { name: "Save my choice" }),
    );
    expect(onSave).toHaveBeenCalledWith({
      preferences: false,
      work_context: false,
    });
  });

  it("saves the switches the person turned on", async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(
      <ConsentCard consent={CONSENT} onSave={onSave} settingsHref="/me" />,
    );
    await userEvent.click(
      screen.getByRole("switch", { name: "Remember my work context" }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Save my choice" }),
    );
    expect(onSave).toHaveBeenCalledWith({
      preferences: false,
      work_context: true,
    });
    expect(
      screen
        .getByRole("link", { name: "Change it later in your settings" })
        .getAttribute("href"),
    ).toBe("/me");
  });

  it("says when the choice could not be saved", async () => {
    const onSave = vi.fn().mockRejectedValue(new Error("The text changed."));
    render(<ConsentCard consent={CONSENT} onSave={onSave} />);
    await userEvent.click(
      screen.getByRole("button", { name: "Save my choice" }),
    );
    expect((await screen.findByRole("alert")).textContent).toContain(
      "The text changed.",
    );
  });
});
