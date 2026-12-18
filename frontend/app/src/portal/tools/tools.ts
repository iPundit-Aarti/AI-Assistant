// Turning the Tools page's text fields into API values (task 8.3, DESIGN §13).

export type Parsed<T> = { value: T; error?: undefined } | { error: string };

/** Principals typed as "role:engineering, everyone"; blanks dropped. */
export const principalsFromText = (text: string): string[] =>
  text
    .split(/[,\n]/)
    .map((part) => part.trim())
    .filter(Boolean);

/** Headers or secrets typed one per line as "Name: value". Empty text gives {}. */
export function headerLines(text: string): Parsed<Record<string, string>> {
  const headers: Record<string, string> = {};
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    if (!line) continue;
    const colon = line.indexOf(":");
    const name = colon > 0 ? line.slice(0, colon).trim() : "";
    if (!name) {
      return {
        error: `Write each line as "Name: value" ("${line.slice(0, 40)}").`,
      };
    }
    headers[name] = line.slice(colon + 1).trim();
  }
  return { value: headers };
}

/** Headers shown back as "Name: value" lines. */
export const headerText = (headers: unknown): string =>
  headers && typeof headers === "object"
    ? Object.entries(headers as Record<string, unknown>)
        .map(([name, value]) => `${name}: ${String(value)}`)
        .join("\n")
    : "";

/** A JSON object typed in a text field. Empty text gives `empty`. */
export function jsonObject(
  text: string,
  empty: Record<string, unknown> | null = {},
): Parsed<Record<string, unknown> | null> {
  if (!text.trim()) return { value: empty };
  try {
    const value: unknown = JSON.parse(text);
    if (value && typeof value === "object" && !Array.isArray(value)) {
      return { value: value as Record<string, unknown> };
    }
  } catch {
    return { error: "This isn't valid JSON. Check quotes, commas and braces." };
  }
  return { error: "Write a JSON object, starting with { and ending with }." };
}

/** Starting arguments for the test panel: each parameter of the schema, empty. */
export function argumentsTemplate(parameters: unknown): string {
  const properties =
    parameters && typeof parameters === "object"
      ? (parameters as { properties?: unknown }).properties
      : undefined;
  if (!properties || typeof properties !== "object") return "{}";
  const blank = Object.fromEntries(
    Object.keys(properties).map((name) => [name, ""]),
  );
  return JSON.stringify(blank, null, 2);
}

/** Placeholders like {id} in an HTTP tool's URL template, in order. */
export const urlPlaceholders = (url: string): string[] =>
  [...url.matchAll(/\{([A-Za-z_][A-Za-z0-9_]*)\}/g)].map(
    (match) => match[1] ?? "",
  );

/** A parameters schema with one text property per placeholder (for a new HTTP tool). */
export function parametersFor(url: string): Record<string, unknown> {
  const names = [...new Set(urlPlaceholders(url))];
  return {
    type: "object",
    properties: Object.fromEntries(
      names.map((name) => [name, { type: "string" }]),
    ),
    required: names,
  };
}
