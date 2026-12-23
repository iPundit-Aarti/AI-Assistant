import { describe, expect, it } from "vitest";

import {
  defaultDomains,
  domainsLeftEmpty,
  hostOf,
  modeLabel,
  parseLines,
} from "./website";

describe("one per line boxes", () => {
  it("keeps every line the admin typed, trimmed, without empty lines", () => {
    expect(
      parseLines("https://a.example/\r\n\n  https://b.example/  \n"),
    ).toEqual(["https://a.example/", "https://b.example/"]);
  });
});

describe("allowed domains", () => {
  it("default to the hosts of the start URLs, bare addresses included", () => {
    expect(
      defaultDomains({
        start_urls: [
          "www.example.com/about",
          "https://docs.example.com/",
          "https://www.example.com/x",
        ],
      }),
    ).toEqual(["www.example.com", "docs.example.com"]);
  });

  it("are empty when nothing was typed", () => {
    expect(domainsLeftEmpty({})).toBe(true);
    expect(domainsLeftEmpty({ allowed_domains: ["a.example"] })).toBe(false);
  });

  it("ignore addresses that are not web addresses", () => {
    expect(hostOf("mailto:info@example.com")).toBeNull();
    expect(hostOf("")).toBeNull();
  });
});

describe("mode label", () => {
  it("names the website mode and nothing for other types", () => {
    expect(modeLabel("website", { mode: "live" })).toBe("Live (not stored)");
    expect(modeLabel("website", {})).toBe("Indexed (stored)");
    expect(modeLabel("upload", {})).toBeNull();
  });
});
