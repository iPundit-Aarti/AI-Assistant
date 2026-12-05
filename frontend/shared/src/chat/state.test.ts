import { describe, expect, it } from "vitest";

import { type ChatState, chatReducer, emptyChat, fromSaved } from "./state";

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

  it("keeps tool confirmations and handover offers for the placeholders", () => {
    const state = streamed(
      ["confirm_tool", { call_id: "t1", name: "create_ticket", args: {} }],
      ["offer_human", { reason: "low_confidence" }],
    );
    expect(state.messages[1]?.confirmTool?.name).toBe("create_ticket");
    expect(state.messages[1]?.offerHuman).toBe("low_confidence");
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
      { id: "f1", name: "door.png", mime: "image/png", size: 10 },
    ]);
    expect(state.running).toBe(false);
  });
});
