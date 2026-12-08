import { describe, expect, it } from "vitest";

import { dueAlerts, newArrivals, waitText, waitedNow } from "./notify";
import type { Waiting } from "./queries";

function waiting(id: string, waited: number): Waiting {
  return {
    conversation_id: id,
    title: null,
    channel: "widget",
    person: "Priya",
    reason: "user_request",
    waiting_since: "2026-12-08T10:00:00Z",
    waited_seconds: waited,
  };
}

describe("agent console notifications", () => {
  it("counts the wait from the server's number plus the time since reading", () => {
    expect(waitedNow(waiting("a", 30), 1_000, 11_000)).toBe(40);
  });

  it("finds new arrivals in the queue", () => {
    const items = [waiting("a", 5), waiting("b", 1)];
    expect(
      newArrivals(items, new Set(["a"])).map((i) => i.conversation_id),
    ).toEqual(["b"]);
  });

  it("alerts once when someone waited longer than the limit", () => {
    const items = [waiting("a", 100), waiting("b", 10)];
    const due = dueAlerts(items, 0, 25_000, 120, new Set());
    expect(due.map((i) => i.conversation_id)).toEqual(["a"]);
    expect(dueAlerts(items, 0, 25_000, 120, new Set(["a"]))).toEqual([]);
    expect(dueAlerts(items, 0, 25_000, 0, new Set())).toEqual([]);
  });

  it("writes waits in plain words", () => {
    expect(waitText(45)).toBe("45 s");
    expect(waitText(180)).toBe("3 min");
    expect(waitText(3900)).toBe("1 h 5 min");
    expect(waitText(7200)).toBe("2 h");
  });
});
