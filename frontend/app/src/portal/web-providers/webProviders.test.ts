import { describe, expect, it } from "vitest";

import { type WebProviderForm, webProviderBody } from "./webProviders";

const form = (extra: Partial<WebProviderForm> = {}): WebProviderForm => ({
  kind: "searxng",
  name: " Searx ",
  enabled: true,
  priority: "",
  dailyLimit: "",
  endpoint: " https://searx.test ",
  allowPrivateNetwork: false,
  apiKey: "",
  removeKey: false,
  ...extra,
});

describe("webProviderBody", () => {
  it("trims values and uses the defaults", () => {
    expect(webProviderBody(form(), false)).toEqual({
      value: {
        kind: "searxng",
        name: "Searx",
        enabled: true,
        priority: 100,
        daily_limit: null,
        config: { endpoint: "https://searx.test" },
        secrets: {},
      },
    });
  });

  it("needs an address for self-hosted kinds", () => {
    expect(webProviderBody(form({ endpoint: "" }), false).error).toMatch(
      /address/,
    );
    expect(
      webProviderBody(form({ endpoint: "searx.test" }), false).error,
    ).toMatch(/http/);
  });

  it("drops the address for hosted kinds and sends the key", () => {
    const result = webProviderBody(
      form({ kind: "serper", apiKey: " k ", allowPrivateNetwork: true }),
      false,
    );
    expect(result.value?.config).toEqual({});
    expect(result.value?.secrets).toEqual({ api_key: "k" });
  });

  it("keeps the saved key on an edit unless removed or retyped", () => {
    const kind = { kind: "serper" as const };
    expect(webProviderBody(form(kind), true).value).not.toHaveProperty(
      "secrets",
    );
    expect(
      webProviderBody(form({ ...kind, removeKey: true }), true).value?.secrets,
    ).toEqual({});
  });

  it("checks order and daily limit", () => {
    expect(webProviderBody(form({ priority: "-1" }), false).error).toMatch(
      /Order/,
    );
    expect(webProviderBody(form({ dailyLimit: "1.5" }), false).error).toMatch(
      /limit/,
    );
    expect(
      webProviderBody(form({ dailyLimit: "200" }), false).value?.daily_limit,
    ).toBe(200);
  });

  it("sends private network only with an address", () => {
    const result = webProviderBody(form({ allowPrivateNetwork: true }), false);
    expect(result.value?.config).toEqual({
      endpoint: "https://searx.test",
      allow_private_network: true,
    });
  });
});
