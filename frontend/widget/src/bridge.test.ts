import { describe, expect, it, vi } from "vitest";

import { Bridge, cleanContext } from "./bridge";

describe("Bridge", () => {
  it("passes host page calls to the widget", () => {
    const bridge = new Bridge();
    const open = vi.fn();
    bridge.handle("open", open);
    bridge.call("open");
    expect(open).toHaveBeenCalledOnce();
  });

  it("keeps calls made before the widget is ready, then delivers them in order", () => {
    const bridge = new Bridge();
    bridge.call("send", "first");
    bridge.call("send", "second");
    const send = vi.fn();
    bridge.handle("send", send);
    expect(send.mock.calls).toEqual([["first"], ["second"]]);
    bridge.call("send", "third");
    expect(send).toHaveBeenCalledTimes(3);
  });

  it("stops delivering once the handler is removed", () => {
    const bridge = new Bridge();
    const close = vi.fn();
    const remove = bridge.handle("close", close);
    remove();
    bridge.call("close");
    expect(close).not.toHaveBeenCalled();
  });
});

describe("cleanContext", () => {
  it("keeps a page name and record ID", () => {
    expect(
      cleanContext({ page: " Leave Request ", recordId: "LR-1042" }),
    ).toEqual({ page: "Leave Request", recordId: "LR-1042" });
  });

  it("shortens values to what Lumen accepts", () => {
    const context = cleanContext({
      page: "x".repeat(500),
      recordId: "y".repeat(500),
    });
    expect(context?.page).toHaveLength(200);
    expect(context?.recordId).toHaveLength(100);
  });

  it("drops anything else, including roles or groups (they never come from the page)", () => {
    expect(cleanContext({ groups: ["admin"] } as never)).toBeNull();
    expect(cleanContext(null)).toBeNull();
    expect(cleanContext({ page: 42, recordId: "" } as never)).toBeNull();
  });
});
