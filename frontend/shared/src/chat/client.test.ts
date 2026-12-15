import { afterEach, describe, expect, it, vi } from "vitest";

import { streamAnswer } from "./client";

function streamed(): Response {
  return new Response(
    'event: done\ndata: {"message_id":"a1","text":"Hi","confidence":1,"low_confidence":false,"stopped":false}\n\n',
    { status: 200, headers: { "Content-Type": "text/event-stream" } },
  );
}

function sentBody(fetchMock: {
  mock: { calls: Parameters<typeof fetch>[] };
}): unknown {
  const init = fetchMock.mock.calls[0]?.[1];
  return JSON.parse(String(init?.body));
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("streamAnswer", () => {
  it("sends the page the person is on (the widget's setContext) with the question", async () => {
    const fetchMock = vi.fn<typeof fetch>(() => Promise.resolve(streamed()));
    vi.stubGlobal("fetch", fetchMock);
    const events: string[] = [];
    await streamAnswer(
      "c1",
      {
        text: "How many days?",
        fileIds: [],
        context: { page: "Leave Request", recordId: "LR-1042" },
      },
      (event) => events.push(event.event),
    );
    expect(sentBody(fetchMock)).toEqual({
      text: "How many days?",
      file_ids: [],
      context: { page: "Leave Request", record_id: "LR-1042" },
    });
    expect(events).toEqual(["done"]);
  });

  it("sends no context when the page gave none", async () => {
    const fetchMock = vi.fn<typeof fetch>(() => Promise.resolve(streamed()));
    vi.stubGlobal("fetch", fetchMock);
    await streamAnswer("c1", { text: "Hi", fileIds: [] }, () => undefined);
    expect(sentBody(fetchMock)).toEqual({ text: "Hi", file_ids: [] });
  });

  it("regenerates without a body (the earlier question and hint are used)", async () => {
    const fetchMock = vi.fn<typeof fetch>(() => Promise.resolve(streamed()));
    vi.stubGlobal("fetch", fetchMock);
    await streamAnswer("c1", "regenerate", () => undefined);
    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      `${globalThis.location.origin}/api/conversations/c1/regenerate`,
    );
    const init = fetchMock.mock.calls[0]?.[1];
    expect(init?.body).toBeUndefined();
  });

  it("edits the last question with only its new text", async () => {
    const fetchMock = vi.fn<typeof fetch>(() => Promise.resolve(streamed()));
    vi.stubGlobal("fetch", fetchMock);
    await streamAnswer("c1", { edit: "How much leave?" }, () => undefined);
    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      `${globalThis.location.origin}/api/conversations/c1/edit`,
    );
    expect(sentBody(fetchMock)).toEqual({ text: "How much leave?" });
  });
});
