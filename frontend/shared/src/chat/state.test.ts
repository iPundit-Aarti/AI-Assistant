import { describe, expect, it } from "vitest";

import {
  type ChatState,
  type SourceActionCard,
  chatReducer,
  emptyChat,
  fromLive,
  fromSaved,
  lastQuestionIndex,
} from "./state";

function asking(text = "How much leave?"): ChatState {
  return chatReducer(emptyChat, {
    type: "asked",
    question: { id: "q1", text, files: [] },
    pendingId: "pending",
  });
}

function streamed(...events: [string, unknown][]): ChatState {
  return events.reduce(
    (state, [event, data]) =>
      chatReducer(state, { type: "event", event: { event, data } }),
    asking(),
  );
}

describe("chatReducer", () => {
  it("adds and updates structured source-action cards by action ID", () => {
    const card: SourceActionCard = {
      action_id: "action-1",
      status: "file_required",
      file_count: 0,
      audience_change_warning: false,
      broadened_sources_count: 0,
      expires_at: "2026-12-17T00:00:00Z",
      filename: null,
      file_kind: null,
      columns: [],
      sections: [],
      column_risks: {},
      import_type: null,
      dataset: null,
      files: [],
      audience_columns: {},
      exclusions: { columns: [], row_conditions: [], sections: [] },
      result: null,
      attachment_choice: false,
    };
    const started = chatReducer(emptyChat, {
      type: "source-action",
      card,
    });
    const completed = chatReducer(started, {
      type: "source-action",
      card: { ...card, status: "complete" },
    });

    expect(completed.messages).toHaveLength(1);
    expect(completed.messages[0]?.id).toBe("action-1");
    expect(completed.messages[0]?.sourceAction?.status).toBe("complete");
  });

  it("adds the question and an answer that is being written", () => {
    const state = asking();
    expect(state.running).toBe(true);
    expect(state.messages.map((m) => [m.role, m.status])).toEqual([
      ["user", "done"],
      ["assistant", "streaming"],
    ]);
  });

  it("grows the answer in place from the stream", () => {
    const state = streamed(
      ["start", { message_id: "a1", model: "fake" }],
      ["status", { text: "Searching 3 sources" }],
      ["token", { text: "You get " }],
      ["token", { text: "20 days [1]." }],
    );
    const answer = state.messages[1];
    expect(answer?.id).toBe("a1");
    expect(answer?.text).toBe("You get 20 days [1].");
    expect(answer?.statusText).toBeNull(); // words replace "Searching…"
    expect(state.running).toBe(true);
  });

  it("shows what is happening before the first words", () => {
    const state = streamed(["status", { text: "Searching 3 sources" }]);
    expect(state.messages[1]?.statusText).toBe("Searching 3 sources");
  });

  it("finishes with the cleaned text, the citations and the confidence", () => {
    const citation = {
      n: 1,
      chunk_id: "c1",
      document_id: "d1",
      title: "Leave policy",
      url: null,
      origin: "knowledge",
      snippet: "Employees get 20 days",
    };
    const state = streamed(
      ["start", { message_id: "a1", model: "fake" }],
      ["token", { text: "You get 20 days [1] [7]." }],
      ["citations", [citation]],
      [
        "done",
        {
          message_id: "a1",
          text: "You get 20 days [1].",
          confidence: 0.2,
          low_confidence: true,
          stopped: false,
        },
      ],
    );
    const answer = state.messages[1];
    expect(answer?.text).toBe("You get 20 days [1].");
    expect(answer?.citations).toEqual([citation]);
    expect(answer?.lowConfidence).toBe(true);
    expect(answer?.status).toBe("done");
    expect(state.running).toBe(false);
  });

  it("marks a stopped answer", () => {
    const state = streamed([
      "done",
      {
        message_id: "a1",
        text: "You get",
        confidence: 0,
        low_confidence: false,
        stopped: true,
      },
    ]);
    expect(state.messages[1]?.status).toBe("stopped");
  });

  it("ends with the error's plain words", () => {
    const state = streamed([
      "error",
      {
        code: "model_unavailable",
        text: "The AI model didn't respond. Please try again.",
      },
    ]);
    expect(state.messages[1]?.status).toBe("error");
    expect(state.messages[1]?.error).toBe(
      "The AI model didn't respond. Please try again.",
    );
    expect(state.running).toBe(false);
  });

  it("keeps tool confirmations and handover offers", () => {
    const state = streamed(
      ["confirm_tool", { call_id: "t1", name: "create_ticket", args: {} }],
      ["offer_human", { reason: "low_confidence" }],
    );
    expect(state.messages[1]?.confirmTool?.name).toBe("create_ticket");
    expect(state.messages[1]?.offerHuman).toBe("low_confidence");
  });

  it("hides the confirmation card once the person answered or the tool ran", () => {
    const waiting = streamed([
      "confirm_tool",
      { call_id: "t1", name: "create_ticket", args: { title: "VPN" } },
    ]);
    expect(waiting.messages[1]?.confirmTool?.args).toEqual({ title: "VPN" });
    const other = chatReducer(waiting, { type: "toolAnswered", callId: "t2" });
    expect(other.messages[1]?.confirmTool?.call_id).toBe("t1");
    const answered = chatReducer(waiting, {
      type: "toolAnswered",
      callId: "t1",
    });
    expect(answered.messages[1]?.confirmTool).toBeNull();
    const ran = chatReducer(waiting, {
      type: "event",
      event: {
        event: "tool",
        data: { name: "create_ticket", state: "running" },
      },
    });
    expect(ran.messages[1]?.confirmTool).toBeNull();
  });

  it("says a cancelled tool didn't run and ends the wait when the answer ends", () => {
    const cancelled = streamed(
      ["confirm_tool", { call_id: "t1", name: "create_ticket", args: {} }],
      ["tool", { name: "create_ticket", state: "cancelled" }],
    );
    expect(cancelled.messages[1]?.confirmTool).toBeNull();
    expect(cancelled.messages[1]?.statusText).toBe(
      "Cancelled: create_ticket didn't run",
    );
    const stopped = streamed(
      ["confirm_tool", { call_id: "t1", name: "create_ticket", args: {} }],
      ["done", { message_id: "m1", stopped: true }],
    );
    expect(stopped.messages[1]?.confirmTool).toBeNull();
  });

  it("drops the pending answer when the message went to a person", () => {
    const state = streamed(["forwarded", { message_id: "q1" }]);
    expect(state.messages.map((m) => m.role)).toEqual(["user"]);
    expect(state.running).toBe(false);
  });

  it("replaces the last answer when regenerating", () => {
    const answered = streamed([
      "done",
      {
        message_id: "a1",
        text: "Old",
        confidence: 0.9,
        low_confidence: false,
        stopped: false,
      },
    ]);
    const state = chatReducer(answered, {
      type: "regenerating",
      pendingId: "p2",
    });
    expect(state.messages.map((m) => [m.id, m.text])).toEqual([
      ["q1", "How much leave?"],
      ["p2", ""],
    ]);
  });

  it("edits the last question and replaces its answer", () => {
    const answered = streamed([
      "done",
      {
        message_id: "a1",
        text: "Old",
        confidence: 0.9,
        low_confidence: false,
        stopped: false,
      },
    ]);
    const state = chatReducer(answered, {
      type: "editing",
      text: "How much annual leave?",
      pendingId: "p2",
    });
    expect(state.running).toBe(true);
    expect(state.messages.map((m) => [m.id, m.role, m.text])).toEqual([
      ["q1", "user", "How much annual leave?"],
      ["p2", "assistant", ""],
    ]);
    expect(state.messages[1]?.status).toBe("streaming");
  });

  it("finds the last question", () => {
    const answered = streamed(["start", { message_id: "a1", model: "fake" }]);
    expect(lastQuestionIndex(answered.messages)).toBe(0);
    expect(lastQuestionIndex([])).toBe(-1);
  });

  it("records feedback on one answer", () => {
    const answered = streamed(["start", { message_id: "a1", model: "fake" }]);
    const state = chatReducer(answered, {
      type: "feedback",
      messageId: "a1",
      value: -1,
    });
    expect(state.messages[1]?.feedback).toBe(-1);
  });

  it("reads saved messages", () => {
    const state = chatReducer(emptyChat, {
      type: "loaded",
      messages: [
        fromSaved({
          id: "q1",
          role: "user",
          text: "Hi",
          citations: [],
          confidence: null,
          low_confidence: false,
          feedback: null,
          created_at: "2026-12-05T10:00:00Z",
          attachments: [
            { file_id: "f1", name: "door.png", mime: "image/png", size: 10 },
          ],
        }),
      ],
    });
    expect(state.messages[0]?.files).toEqual([
      {
        id: "f1",
        name: "door.png",
        mime: "image/png",
        size: 10,
        status: "ready",
      },
    ]);
    expect(state.running).toBe(false);
  });

  // Talking to a person (task 10.3).
  it("shows an agent's reply with their name and notes who handles it", () => {
    const waiting = chatReducer(streamed(["done", { text: "20 days." }]), {
      type: "handover",
      state: "waiting_for_agent",
    });
    expect(waiting.handover).toEqual({
      state: "waiting_for_agent",
      agentName: null,
    });
    const reply = fromLive({
      id: "m9",
      role: "agent",
      text: "Hi, I'm Alex.",
      author_name: "Alex Agent",
    });
    const state = chatReducer(waiting, { type: "incoming", message: reply });
    expect(state.messages.at(-1)).toMatchObject({
      role: "agent",
      text: "Hi, I'm Alex.",
      authorName: "Alex Agent",
    });
    expect(state.handover).toEqual({
      state: "with_agent",
      agentName: "Alex Agent",
    });
    // The same message again (after a reconnect) isn't added twice.
    expect(
      chatReducer(state, { type: "incoming", message: reply }).messages,
    ).toHaveLength(state.messages.length);
  });

  it("ignores the person's own messages and answers from live updates", () => {
    const state = chatReducer(asking(), {
      type: "incoming",
      message: fromLive({ id: "q1-saved", role: "user", text: "How much?" }),
    });
    expect(state.messages.map((m) => m.role)).toEqual(["user", "assistant"]);
  });

  it("goes back to the assistant when the agent returns the conversation", () => {
    const withAgent = chatReducer(emptyChat, {
      type: "handover",
      state: "with_agent",
      agentName: "Alex Agent",
    });
    expect(withAgent.handover.agentName).toBe("Alex Agent");
    const back = chatReducer(withAgent, { type: "handover", state: "bot" });
    expect(back.handover).toEqual({ state: "bot", agentName: null });
  });

  it("notes a person was asked for during an answer", () => {
    const state = streamed(["handover", { state: "waiting_for_agent" }]);
    expect(state.handover.state).toBe("waiting_for_agent");
    expect(state.running).toBe(true); // the answer still finishes
  });

  // Task 10.4: nobody available, waiting information, a message left for support.
  const INFO = {
    waiting_since: null,
    usual_wait_minutes: 2,
    wait_alert_seconds: 120,
    can_leave_message: true,
    contact_email: "priya@example.com",
  };

  it("says why nobody can join and keeps the conversation with the assistant", () => {
    const state = chatReducer(emptyChat, {
      type: "desk",
      state: "bot",
      info: INFO,
      nobody: "outside_hours",
      sentTo: null,
    });
    expect(state.handover.state).toBe("bot");
    expect(state.desk).toEqual({
      info: INFO,
      nobody: "outside_hours",
      sentTo: null,
    });
  });

  it("forgets 'nobody available' and 'message sent' when the state changes", () => {
    const left = chatReducer(emptyChat, {
      type: "desk",
      state: "bot",
      info: INFO,
      nobody: null,
      sentTo: "priya@example.com",
    });
    // The same state again (the live update of our own change) keeps the note.
    expect(
      chatReducer(left, { type: "handover", state: "bot" }).desk.sentTo,
    ).toBe("priya@example.com");
    const waiting = chatReducer(left, {
      type: "handover",
      state: "waiting_for_agent",
    });
    expect(waiting.desk.sentTo).toBeNull();
    expect(waiting.desk.info).toEqual(INFO);
  });
});
