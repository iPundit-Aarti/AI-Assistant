import { setBearerToken } from "@lumen/shared";
import { afterEach, describe, expect, it, vi } from "vitest";

import { renewIn, signIn } from "./session";

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const SESSION = {
  token: "session-1",
  expires_in: 1800,
  anonymous: false,
  display_name: "Priya S",
};

afterEach(() => {
  vi.unstubAllGlobals();
  setBearerToken(null);
});

function calls(fetchMock: ReturnType<typeof vi.fn>) {
  return fetchMock.mock.calls.map(([url, init]) => ({
    url: String(url),
    init: init as RequestInit,
  }));
}

describe("signIn (task 7.2)", () => {
  it("gets the host app's token, then a widget session", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(json(200, { token: "host-jwt" }))
      .mockResolvedValueOnce(json(201, SESSION));
    vi.stubGlobal("fetch", fetchMock);

    const result = await signIn({ widgetId: "w1", tokenUrl: "/lumen-token" });

    expect(result).toEqual({
      status: "ready",
      token: "session-1",
      expiresIn: 1800,
    });
    const [host, lumen] = calls(fetchMock);
    // The host's own endpoint, with the host's cookies.
    expect(host?.url).toBe("/lumen-token");
    expect(host?.init.credentials).toBe("include");
    // Lumen, never with cookies.
    expect(lumen?.url).toMatch(/\/api\/widget\/session$/);
    expect(lumen?.init.credentials).toBe("omit");
    expect(JSON.parse(String(lumen?.init.body))).toEqual({
      widget_id: "w1",
      token: "host-jwt",
    });
  });

  it("says when the person isn't signed in to the host app", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(json(401, {})));
    const result = await signIn({ widgetId: "w1", tokenUrl: "/lumen-token" });
    expect(result.status).toBe("host-signed-out");
  });

  it("shows Lumen's reason when it refuses", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValueOnce(json(200, { token: "host-jwt" }))
        .mockResolvedValueOnce(
          json(401, {
            code: "widget_sign_in_refused",
            message:
              "This person can't use the assistant. Ask your administrator.",
            details: { reason: "user" },
          }),
        ),
    );
    const result = await signIn({ widgetId: "w1", tokenUrl: "/lumen-token" });
    expect(result).toEqual({
      status: "refused",
      message: "This person can't use the assistant. Ask your administrator.",
    });
  });

  it("signs in an anonymous visitor without a token, keeping the earlier session", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(json(201, { ...SESSION, anonymous: true }));
    vi.stubGlobal("fetch", fetchMock);
    await signIn({ widgetId: "w1", tokenUrl: null }, "earlier-session");
    const [lumen] = calls(fetchMock);
    expect(JSON.parse(String(lumen?.init.body))).toEqual({ widget_id: "w1" });
    expect(new Headers(lumen?.init.headers).get("Authorization")).toBe(
      "Bearer earlier-session",
    );
  });

  it("can't reach Lumen or the host", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("offline")));
    expect(
      (await signIn({ widgetId: "w1", tokenUrl: "/lumen-token" })).status,
    ).toBe("unreachable");
    expect((await signIn({ widgetId: "w1", tokenUrl: null })).status).toBe(
      "unreachable",
    );
  });
});

describe("renewIn", () => {
  it("renews two minutes before the session ends, at least after 30 seconds", () => {
    expect(renewIn(1800)).toBe(1680_000);
    expect(renewIn(60)).toBe(30_000);
  });
});
