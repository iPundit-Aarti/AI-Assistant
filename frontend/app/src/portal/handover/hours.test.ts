import { describe, expect, it } from "vitest";

import { DAYS, fromHours, toHours } from "./hours";

describe("business hours in the form", () => {
  it("always open when nothing is saved, with weekdays ready to switch on", () => {
    const form = fromHours(null);
    expect(form.always).toBe(true);
    expect(form.timezone).toBe("UTC");
    expect(form.days.map((day) => day.open)).toEqual([
      true,
      true,
      true,
      true,
      true,
      false,
      false,
    ]);
    expect(toHours(form)).toBeNull();
  });

  it("reads saved hours and writes back only the open days", () => {
    const saved = {
      timezone: "Asia/Kolkata",
      days: { mon: "09:00-17:30", sat: "10:00-13:00" },
    };
    const form = fromHours(saved);
    expect(form.always).toBe(false);
    expect(form.days[0]).toEqual({
      day: "mon",
      open: true,
      start: "09:00",
      end: "17:30",
    });
    expect(form.days[1]?.open).toBe(false);
    expect(toHours(form)).toEqual(saved);
  });

  it("all days closed is allowed (support never online)", () => {
    const form = fromHours({ timezone: "UTC", days: {} });
    expect(form.always).toBe(false);
    expect(form.days.every((day) => !day.open)).toBe(true);
    expect(toHours(form)).toEqual({ timezone: "UTC", days: {} });
  });

  it("names every day of the week once", () => {
    expect(DAYS.map((day) => day.key)).toEqual([
      "mon",
      "tue",
      "wed",
      "thu",
      "fri",
      "sat",
      "sun",
    ]);
  });
});
