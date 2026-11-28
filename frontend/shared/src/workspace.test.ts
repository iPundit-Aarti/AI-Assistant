import { describe, expect, it } from "vitest";

// Placeholder: proves CI runs this package's tests. Replace with real tests.
describe("@lumen/shared", () => {
  it("runs tests in CI", () => {
    expect(import.meta.env.MODE).toBe("test");
  });
});
