import { describe, expect, it } from "vitest";

import { SseParser, readStream } from "./sse";

describe("SseParser", () => {
  it("reads whole events", () => {
    const parser = new SseParser();
    const events = parser.push(
      'event: start\ndata: {"message_id": "m1", "model": "fake"}\n\n' +
        'event: token\ndata: {"text": "Hello "}\n\n',
    );
    expect(events).toEqual([
      { event: "start", data: { message_id: "m1", model: "fake" } },
      { event: "token", data: { text: "Hello " } },
    ]);
  });

  it("keeps a half-received event until the rest arrives", () => {
    const parser = new SseParser();
    expect(parser.push('event: token\ndata: {"te')).toEqual([]);
    expect(parser.push('xt": "a"}\n')).toEqual([]);
    expect(parser.push("\n")).toEqual([
      { event: "token", data: { text: "a" } },
    ]);
  });

  it("accepts Windows line endings and skips comments and broken data", () => {
    const parser = new SseParser();
    const events = parser.push(
      ': keep-alive\r\n\r\nevent: status\r\ndata: {"text": "Searching"}\r\n\r\n' +
        "event: token\ndata: not json\n\n",
    );
    expect(events).toEqual([{ event: "status", data: { text: "Searching" } }]);
  });
});

describe("readStream", () => {
  it("passes every event of a streamed body to the handler", async () => {
    const encoder = new TextEncoder();
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode('event: token\ndata: {"text": "a"}'));
        controller.enqueue(
          encoder.encode('\n\nevent: done\ndata: {"confidence": 0.9}\n\n'),
        );
        controller.close();
      },
    });
    const seen: string[] = [];
    await readStream(body, (event) => seen.push(event.event));
    expect(seen).toEqual(["token", "done"]);
  });
});
