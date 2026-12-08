import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { HandoverBar, nobodyText, waitText } from "./handover";
import type { Desk } from "./state";

/*
 * Task 10.4 (DESIGN §15.3, §17.2): the user side of handover. Outside business hours the
 * person gets the "leave a message" form; while waiting they see the usual wait and can
 * cancel; after the wait alert the message changes and the form is offered.
 */
const INFO = {
  waiting_since: null as string | null,
  usual_wait_minutes: 2 as number | null,
  wait_alert_seconds: 120,
  can_leave_message: true,
  contact_email: "priya@example.com" as string | null,
};

function desk(
  changes: Partial<Desk> = {},
  info: Partial<typeof INFO> = {},
): Desk {
  return { info: { ...INFO, ...info }, nobody: null, sentTo: null, ...changes };
}

afterEach(() => vi.useRealTimers());

describe("the wait message", () => {
  it("says the usual wait, or that someone will come soon", () => {
    expect(waitText(2, false)).toBe(
      "Connecting you with a person. Usual wait about 2 minutes.",
    );
    expect(waitText(1, false)).toBe(
      "Connecting you with a person. Usual wait about 1 minute.",
    );
    expect(waitText(null, false)).toBe(
      "Connecting you with a person. Someone will be with you soon.",
    );
    expect(waitText(2, true)).toMatch(/still busy/);
  });

  it("says when it's outside support hours", () => {
    expect(nobodyText("outside_hours")).toMatch(/outside support hours/);
    expect(nobodyText("no_agent")).toBe(
      "No one from support is available right now.",
    );
  });
});

describe("check: outside business hours the person gets the form", () => {
  it("shows the form with their email, sends it, then thanks them", async () => {
    const user = userEvent.setup();
    const onLeaveMessage = vi.fn().mockResolvedValue(undefined);
    const { rerender } = render(
      <HandoverBar
        state="bot"
        agentName={null}
        desk={desk({ nobody: "outside_hours" })}
        onRequestHuman={vi.fn()}
        onLeaveMessage={onLeaveMessage}
      />,
    );
    expect(screen.getByRole("status")).toHaveTextContent(
      "outside support hours",
    );
    const email = screen.getByLabelText("Your email");
    expect(email).toHaveValue("priya@example.com");
    const send = screen.getByRole("button", { name: "Send message" });
    expect(send).toBeDisabled(); // no message yet
    await user.type(
      screen.getByLabelText("Your message"),
      "My laptop won't start.",
    );
    await user.click(send);
    expect(onLeaveMessage).toHaveBeenCalledWith(
      "priya@example.com",
      "My laptop won't start.",
    );

    rerender(
      <HandoverBar
        state="bot"
        agentName={null}
        desk={desk({ sentTo: "priya@example.com" })}
        onRequestHuman={vi.fn()}
        onLeaveMessage={onLeaveMessage}
      />,
    );
    expect(screen.getByRole("status")).toHaveTextContent(
      "Support will answer you at priya@example.com",
    );
  });

  it("shows why it wasn't sent and keeps what they wrote", async () => {
    const user = userEvent.setup();
    const { ApiError } = await import("../api");
    const onLeaveMessage = vi
      .fn()
      .mockRejectedValue(
        new ApiError(502, "message_not_sent", "Your message couldn't be sent."),
      );
    render(
      <HandoverBar
        state="bot"
        agentName={null}
        desk={desk({ nobody: "no_agent" })}
        onRequestHuman={vi.fn()}
        onLeaveMessage={onLeaveMessage}
      />,
    );
    await user.type(screen.getByLabelText("Your message"), "Help please");
    await user.click(screen.getByRole("button", { name: "Send message" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Your message couldn't be sent.",
    );
    expect(screen.getByLabelText("Your message")).toHaveValue("Help please");
  });

  it("without email to support set up there is no form, only the plain message", () => {
    render(
      <HandoverBar
        state="bot"
        agentName={null}
        desk={desk({ nobody: "outside_hours" }, { can_leave_message: false })}
        onRequestHuman={vi.fn()}
        onLeaveMessage={vi.fn()}
      />,
    );
    expect(screen.queryByLabelText("Your message")).toBeNull();
    expect(screen.getByText("Please try again later.")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Talk to a person" }),
    ).toBeInTheDocument();
  });
});

describe("waiting for a person", () => {
  it("shows the usual wait and can be cancelled", async () => {
    const user = userEvent.setup();
    const onCancel = vi.fn();
    render(
      <HandoverBar
        state="waiting_for_agent"
        agentName={null}
        desk={desk({}, { waiting_since: new Date().toISOString() })}
        onRequestHuman={vi.fn()}
        onCancel={onCancel}
        onLeaveMessage={vi.fn()}
      />,
    );
    expect(screen.getByRole("status")).toHaveTextContent(
      "Connecting you with a person. Usual wait about 2 minutes.",
    );
    expect(
      screen.queryByRole("button", { name: "Leave a message" }),
    ).toBeNull();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onCancel).toHaveBeenCalled();
  });

  it("after the wait alert, says everyone is busy and offers the form", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const since = new Date(Date.now() - 115_000).toISOString(); // 5 s before the alert
    render(
      <HandoverBar
        state="waiting_for_agent"
        agentName={null}
        desk={desk({}, { waiting_since: since })}
        onRequestHuman={vi.fn()}
        onCancel={vi.fn()}
        onLeaveMessage={vi.fn()}
      />,
    );
    expect(screen.getByRole("status")).toHaveTextContent("Usual wait");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(6_000);
    });
    expect(screen.getByRole("status")).toHaveTextContent("still busy");
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    await user.click(screen.getByRole("button", { name: "Leave a message" }));
    expect(screen.getByLabelText("Your email")).toHaveValue(
      "priya@example.com",
    );
  });

  it("names the person who is answering", () => {
    render(<HandoverBar state="with_agent" agentName="Alex Agent" />);
    expect(screen.getByRole("status")).toHaveTextContent(
      "You’re talking to Alex Agent.",
    );
  });
});
