// Helpers for the person's settings page (task 9.1).

const CATEGORY_LABELS: Record<string, string> = {
  preferences: "Preference",
  work_context: "Work context",
};

/** "Preference" or "Work context" for a memory's category. */
export const memoryCategoryLabel = (category: string): string =>
  CATEGORY_LABELS[category] ?? category;

/** Data as pretty-printed JSON text. */
export const jsonText = (data: unknown): string =>
  JSON.stringify(data, null, 2);

/** Save data as a JSON file in the browser's downloads. */
export function downloadJson(data: unknown, filename: string): void {
  const url = URL.createObjectURL(
    new Blob([jsonText(data)], { type: "application/json" }),
  );
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}
