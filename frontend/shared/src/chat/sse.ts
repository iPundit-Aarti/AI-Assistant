/*
 * Reading the answer stream (DESIGN §18.1). Sending a message is a POST, which the
 * browser's EventSource can't make, so the response body is read here: events are
 * separated by a blank line, each has an `event:` name and one JSON `data:` line.
 */

export interface SseEvent {
  event: string;
  data: unknown;
}

/** Splits streamed text into events; keeps a half-received event for the next push. */
export class SseParser {
  private buffer = "";

  /** Add received text; the events it completed. */
  push(text: string): SseEvent[] {
    this.buffer += text.replace(/\r\n?/g, "\n");
    const blocks = this.buffer.split("\n\n");
    this.buffer = blocks.pop() ?? "";
    return blocks.flatMap((block) => {
      const event = parseBlock(block);
      return event ? [event] : [];
    });
  }
}

function parseBlock(block: string): SseEvent | null {
  let name = "message";
  const data: string[] = [];
  for (const line of block.split("\n")) {
    if (line.startsWith("event:")) name = line.slice(6).trim();
    else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
  }
  if (data.length === 0) return null; // a comment or keep-alive
  try {
    return { event: name, data: JSON.parse(data.join("\n")) as unknown };
  } catch {
    return null;
  }
}

/** Read a streamed response body to its end, passing each event to `onEvent`. */
export async function readStream(
  body: ReadableStream<Uint8Array>,
  onEvent: (event: SseEvent) => void,
): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  const parser = new SseParser();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    parser.push(decoder.decode(value, { stream: true })).forEach(onEvent);
  }
  parser.push(decoder.decode() + "\n\n").forEach(onEvent);
}
