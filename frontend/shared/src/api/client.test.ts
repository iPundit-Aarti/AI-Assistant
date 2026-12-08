import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { toast } from "../ui";
import {
  ApiError,
  api,
  apiUrl,
  authHeaders,
  call,
  onUnauthorized,
  setApiBase,
  setBearerToken,
  setCsrfToken,
} from "./client";

vi.mock("../ui", () => ({ toast: { error: vi.fn() } }));

function reply(status: number, body?: unknown) {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
  setCsrfToken(null);
  onUnauthorized(null);
  vi.mocked(toast.error).mockClear();
});

afterEach(() => vi.unstubAllGlobals());

const sentHeaders = () => (fetchMock.mock.calls[0]?.[0] as Request).headers;

describe("the API client", () => {
  it("sends the CSRF token with changes, not with reads", async () => {
    setCsrfToken("token-1");
    fetchMock.mockResolvedValueOnce(reply(200, []));
    await api.GET("/api/admin/sources");
    expect(sentHeaders().get("X-CSRF-Token")).toBeNull();

    fetchMock.mockReset().mockResolvedValueOnce(reply(202, { queued: true }));
    await api.POST("/api/admin/sources/{source_id}/sync", {
      params: { path: { source_id: "00000000-0000-0000-0000-000000000001" } },
    });
    expect(sentHeaders().get("X-CSRF-Token")).toBe("token-1");
  });

  it("returns the data of a successful call", async () => {
    fetchMock.mockResolvedValueOnce(reply(200, [{ id: "x", name: "Uploads" }]));
    const sources = await call(api.GET("/api/admin/sources"));
    expect(sources[0]?.name).toBe("Uploads");
  });

  it("shows API errors in plain words and throws them", async () => {
    fetchMock.mockResolvedValueOnce(
      reply(409, {
        code: "conflict",
        message: "Upload sources have nothing to sync.",
        details: {},
      }),
    );
    const failed = call(
      api.POST("/api/admin/sources/{source_id}/sync", {
        params: { path: { source_id: "00000000-0000-0000-0000-000000000001" } },
      }),
    );
    await expect(failed).rejects.toMatchObject({
      status: 409,
      code: "conflict",
    });
    await expect(failed).rejects.toBeInstanceOf(ApiError);
    expect(toast.error).toHaveBeenCalledWith(
      "Upload sources have nothing to sync.",
    );
  });

  it("does not toast sign-in errors: the sign-in page shows them itself", async () => {
    fetchMock.mockResolvedValueOnce(
      reply(401, {
        code: "wrong_credentials",
        message: "Wrong email or password.",
        details: {},
      }),
    );
    const failed = call(
      api.POST("/api/auth/login", { body: { email: "a@b.c", password: "x" } }),
    );
    await expect(failed).rejects.toMatchObject({
      message: "Wrong email or password.",
    });
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("sends people to sign in when their session has ended", async () => {
    const signedOut = vi.fn();
    onUnauthorized(signedOut);
    fetchMock.mockResolvedValueOnce(
      reply(401, {
        code: "not_signed_in",
        message: "Please sign in.",
        details: {},
      }),
    );
    await expect(call(api.GET("/api/admin/sources"))).rejects.toMatchObject({
      status: 401,
    });
    expect(signedOut).toHaveBeenCalledOnce();
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("says when Lumen can't be reached", async () => {
    fetchMock.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    await expect(call(api.GET("/api/admin/sources"))).rejects.toMatchObject({
      code: "unreachable",
    });
    expect(toast.error).toHaveBeenCalledWith(
      "Lumen can't be reached. Check that it is running, then try again.",
    );
  });
});

describe("the widget's use of the client (task 7.2)", () => {
  afterEach(() => {
    setApiBase(null);
    setBearerToken(null);
  });

  it("calls Lumen's own address with the widget session as a bearer token", async () => {
    setApiBase("https://lumen.example.com/");
    setBearerToken("session-1");
    setCsrfToken("ignored");
    fetchMock.mockResolvedValueOnce(reply(201, { id: "c1" }));
    await api.POST("/api/conversations", { body: { remember: true } });
    const request = fetchMock.mock.calls[0]?.[0] as Request;
    expect(request.url).toBe("https://lumen.example.com/api/conversations");
    expect(request.headers.get("Authorization")).toBe("Bearer session-1");
    // A bearer token needs no CSRF token (browsers never send it on their own).
    expect(request.headers.get("X-CSRF-Token")).toBeNull();
    expect(apiUrl("/api/me")).toBe("https://lumen.example.com/api/me");
  });

  it("keeps a path in Lumen's address (behind a portal's /chatbot)", async () => {
    setApiBase("https://portal.example.com/chatbot/");
    fetchMock.mockResolvedValueOnce(reply(201, { id: "c1" }));
    await api.POST("/api/conversations", { body: { remember: true } });
    const request = fetchMock.mock.calls[0]?.[0] as Request;
    expect(request.url).toBe(
      "https://portal.example.com/chatbot/api/conversations",
    );
    expect(apiUrl("/api/live")).toBe(
      "https://portal.example.com/chatbot/api/live",
    );
  });

  it("sends a re-addressed request's body whole, not as a stream (works over HTTP/1.1)", async () => {
    // Copying a request with `new Request(url, request)` makes its body a stream, and
    // Chromium sends streamed bodies only over HTTP/2: the widget's POSTs failed with
    // ERR_ALPN_NEGOTIATION_FAILED (found by the 10.3 Check in task 10.4).
    setApiBase("https://lumen.example.com");
    setBearerToken("session-1");
    fetchMock.mockResolvedValueOnce(reply(201, { id: "c1" }));
    await api.POST("/api/conversations", { body: { remember: true } });
    const request = fetchMock.mock.calls[0]?.[0] as Request;
    expect(request.method).toBe("POST");
    expect(request.headers.get("Content-Type")).toBe("application/json");
    expect(await request.text()).toBe('{"remember":true}');
  });

  it("re-addresses a GET without a body", async () => {
    setApiBase("https://lumen.example.com");
    fetchMock.mockResolvedValueOnce(reply(200, []));
    await api.GET("/api/conversations");
    const request = fetchMock.mock.calls[0]?.[0] as Request;
    expect(request.url).toBe("https://lumen.example.com/api/conversations");
    expect(request.body).toBeNull();
  });

  it("stays quiet about a 401 from /api/me behind a path too", async () => {
    setApiBase("https://portal.example.com/chatbot");
    const handler = vi.fn();
    onUnauthorized(handler);
    fetchMock.mockResolvedValueOnce(
      reply(401, { code: "unauthorized", message: "Sign in." }),
    );
    await expect(call(api.GET("/api/me"))).rejects.toBeInstanceOf(ApiError);
    expect(handler).not.toHaveBeenCalled();
    expect(toast.error).not.toHaveBeenCalled();
    onUnauthorized(null);
  });

  it("keeps the page's own address and no bearer token otherwise", async () => {
    fetchMock.mockResolvedValueOnce(reply(200, []));
    await api.GET("/api/admin/sources");
    const request = fetchMock.mock.calls[0]?.[0] as Request;
    expect(new URL(request.url).origin).toBe(globalThis.location.origin);
    expect(request.headers.get("Authorization")).toBeNull();
    expect(apiUrl("/api/me")).toBe(`${globalThis.location.origin}/api/me`);
    expect(authHeaders()).toEqual({});
  });
});
