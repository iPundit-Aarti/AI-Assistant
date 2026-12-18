import { describe, expect, it } from "vitest";

import {
  argumentsTemplate,
  headerLines,
  headerText,
  jsonObject,
  parametersFor,
  principalsFromText,
} from "./tools";

// Task 8.3: the Tools page's text fields.
describe("principalsFromText", () => {
  it("splits on commas and lines and drops blanks", () => {
    expect(principalsFromText(" role:engineering,\neveryone, ,")).toEqual([
      "role:engineering",
      "everyone",
    ]);
  });
});

describe("headerLines", () => {
  it("reads Name: value lines, keeping colons in the value", () => {
    expect(
      headerLines("Authorization: Bearer a:b\n\nAccept: application/json"),
    ).toEqual({
      value: { Authorization: "Bearer a:b", Accept: "application/json" },
    });
  });

  it("refuses a line without a name", () => {
    expect(headerLines("no colon here").error).toContain("Name: value");
    expect(headerLines(": value").error).toBeDefined();
  });

  it("shows headers back as lines", () => {
    expect(headerText({ Accept: "application/json", "X-A": "1" })).toBe(
      "Accept: application/json\nX-A: 1",
    );
    expect(headerText(undefined)).toBe("");
  });
});

describe("jsonObject", () => {
  it("parses an object and gives the default for empty text", () => {
    expect(jsonObject('{"id": "A-1042"}')).toEqual({ value: { id: "A-1042" } });
    expect(jsonObject("  ")).toEqual({ value: {} });
    expect(jsonObject("", null)).toEqual({ value: null });
  });

  it("refuses broken JSON and non-objects", () => {
    expect(jsonObject("{id:").error).toContain("valid JSON");
    expect(jsonObject("[1]").error).toContain("JSON object");
  });
});

describe("argumentsTemplate", () => {
  it("lists each parameter, empty", () => {
    const schema = { type: "object", properties: { id: {}, rev: {} } };
    expect(JSON.parse(argumentsTemplate(schema))).toEqual({ id: "", rev: "" });
    expect(argumentsTemplate(undefined)).toBe("{}");
  });
});

describe("parametersFor", () => {
  it("makes one required text parameter per placeholder", () => {
    expect(
      parametersFor("https://plm.example.com/parts/{id}?rev={rev}&again={id}"),
    ).toEqual({
      type: "object",
      properties: { id: { type: "string" }, rev: { type: "string" } },
      required: ["id", "rev"],
    });
  });
});
