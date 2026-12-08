// Business hours on the portal's Handover page (task 10.4, DESIGN §15.3 `handover.hours`):
// the saved form ({timezone, days: {mon: "09:00-17:30"}}, or null = always open) and the
// form's rows (one per day, with an open switch and start and end times).

export type Weekday = "mon" | "tue" | "wed" | "thu" | "fri" | "sat" | "sun";

export interface SavedHours {
  timezone: string;
  days?: { [day: string]: string };
}

export interface DayRow {
  day: Weekday;
  open: boolean;
  start: string; // HH:MM
  end: string; // HH:MM, after start
}

export interface HoursForm {
  always: boolean; // no business hours: a person can be asked for at any time
  timezone: string;
  days: DayRow[];
}

export const DAYS: { key: Weekday; label: string }[] = [
  { key: "mon", label: "Monday" },
  { key: "tue", label: "Tuesday" },
  { key: "wed", label: "Wednesday" },
  { key: "thu", label: "Thursday" },
  { key: "fri", label: "Friday" },
  { key: "sat", label: "Saturday" },
  { key: "sun", label: "Sunday" },
];

const WEEKEND: Weekday[] = ["sat", "sun"];
const START = "09:00";
const END = "17:00";

/** The form's rows from the saved hours. */
export function fromHours(saved: SavedHours | null | undefined): HoursForm {
  if (!saved) {
    return {
      always: true,
      timezone: "UTC",
      days: DAYS.map(({ key }) => ({
        day: key,
        open: !WEEKEND.includes(key),
        start: START,
        end: END,
      })),
    };
  }
  const days = saved.days ?? {};
  return {
    always: false,
    timezone: saved.timezone,
    days: DAYS.map(({ key }) => {
      const span = days[key];
      const [start, end] = span ? span.split("-") : [START, END];
      return {
        day: key,
        open: Boolean(span),
        start: start ?? START,
        end: end ?? END,
      };
    }),
  };
}

/** The hours to save from the form; null when always open. */
export function toHours(form: HoursForm): SavedHours | null {
  if (form.always) return null;
  const days: { [day: string]: string } = {};
  for (const row of form.days) {
    if (row.open) days[row.day] = `${row.start}-${row.end}`;
  }
  return { timezone: form.timezone.trim(), days };
}

/** True when an open day's end isn't after its start (the server refuses it). */
export function badRow(row: DayRow): boolean {
  return row.open && !(row.start && row.end && row.end > row.start);
}
