import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { TooltipProvider } from "../ui";
import { AnswerText, MessageView } from "./messages";
import type { ChatMessage, Citation } from "./state";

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
    // A plain click: userEvent's click also hovers and focuses the chip, and each starts
    // the preview's open timer; Radix keeps only the last one, so the first one fires
    // after the test file's window is gone ("window is not defined" on CI, 2026-12-15).
    fireEvent.click(chip);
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

const QUESTION: ChatMessage = {
  id: "q1",
  role: "user",
  text: "How much leave?",
  authorName: null,
  citations: [],
  files: [],
  feedback: null,
  lowConfidence: false,
  status: "done",
  statusText: null,
  error: null,
  confirmTool: null,
  offerHuman: null,
  sourceAction: null,
  searchOffer: null,
};

function question(canEdit: boolean, onEdit = vi.fn()) {
  render(
    <TooltipProvider>
      <MessageView
        message={QUESTION}
        isLastAnswer={false}
        canEdit={canEdit}
        running={false}
        onOpenCitation={() => undefined}
        onRegenerate={() => undefined}
        onEdit={onEdit}
        onFeedback={() => Promise.resolve()}
      />
    </TooltipProvider>,
  );
  return onEdit;
}

describe("Editing the last question", () => {
  it("edits the question and asks again", async () => {
    const onEdit = question(true);
    await userEvent.click(
      screen.getByRole("button", { name: "Edit the question" }),
    );
    const box = screen.getByRole("textbox", { name: "Edit your question" });
    expect((box as HTMLTextAreaElement).value).toBe("How much leave?");
    const save = screen.getByRole("button", { name: "Save and ask again" });
    expect((save as HTMLButtonElement).disabled).toBe(true); // unchanged
    await userEvent.clear(box);
    await userEvent.type(box, "How much annual leave?");
    await userEvent.click(save);
    expect(onEdit).toHaveBeenCalledWith("How much annual leave?");
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  it("cancels without asking again", async () => {
    const onEdit = question(true);
    await userEvent.click(
      screen.getByRole("button", { name: "Edit the question" }),
    );
    await userEvent.type(screen.getByRole("textbox"), " more{Escape}");
    expect(onEdit).not.toHaveBeenCalled();
    expect(screen.getByText("How much leave?")).toBeTruthy();
  });

  it("has no Edit button when the question can't be edited", () => {
    question(false);
    expect(
      screen.queryByRole("button", { name: "Edit the question" }),
    ).toBeNull();
  });
});

const WAITING: ChatMessage = {
  ...QUESTION,
  id: "a1",
  role: "assistant",
  text: "",
  status: "streaming",
  confirmTool: {
    call_id: "t1",
    name: "create_ticket",
    args: { title: "VPN broken" },
  },
};

function waiting(onAnswerTool = vi.fn(() => Promise.resolve())) {
  render(
    <TooltipProvider>
      <MessageView
        message={WAITING}
        isLastAnswer
        running
        onOpenCitation={() => undefined}
        onRegenerate={() => undefined}
        onFeedback={() => Promise.resolve()}
        onAnswerTool={onAnswerTool}
      />
    </TooltipProvider>,
  );
  return onAnswerTool;
}

describe("Confirming a tool", () => {
  it("shows the tool and its details, and allows it", async () => {
    const onAnswerTool = waiting();
    expect(screen.getByText(/create_ticket/)).toBeTruthy();
    expect(screen.getByText(/VPN broken/)).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Allow" }));
    expect(onAnswerTool).toHaveBeenCalledWith("t1", true);
  });

  it("cancels it", async () => {
    const onAnswerTool = waiting();
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onAnswerTool).toHaveBeenCalledWith("t1", false);
  });
});

describe("Private attachment chips", () => {
  it("shows owner-only visibility and removes a ready file", async () => {
    const onRemoveFile = vi.fn(() => Promise.resolve());
    render(
      <TooltipProvider>
        <MessageView
          message={{
            ...QUESTION,
            files: [
              {
                id: "file-1",
                name: "notes.txt",
                mime: "text/plain",
                size: 12,
                status: "ready",
              },
            ],
          }}
          isLastAnswer={false}
          running={false}
          onOpenCitation={() => undefined}
          onRegenerate={() => undefined}
          onFeedback={() => Promise.resolve()}
          onRemoveFile={onRemoveFile}
        />
      </TooltipProvider>,
    );

    expect(screen.getByText("Only you can see this file.")).toBeTruthy();
    expect(screen.getByText("Ready")).toBeTruthy();
    await userEvent.click(
      screen.getByRole("button", { name: "Remove notes.txt" }),
    );
    expect(onRemoveFile).toHaveBeenCalledWith("file-1");
  });

  it("shows a clear reason when an attachment failed", () => {
    render(
      <TooltipProvider>
        <MessageView
          message={{
            ...QUESTION,
            files: [
              {
                id: "",
                name: "broken.pdf",
                mime: "application/pdf",
                size: 12,
                status: "failed",
                error: "This file couldn't be read.",
              },
            ],
          }}
          isLastAnswer={false}
          running={false}
          onOpenCitation={() => undefined}
          onRegenerate={() => undefined}
          onFeedback={() => Promise.resolve()}
        />
      </TooltipProvider>,
    );

    expect(
      screen.getByText("Failed: This file couldn't be read."),
    ).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: "Remove broken.pdf" }),
    ).toBeNull();
  });
});
