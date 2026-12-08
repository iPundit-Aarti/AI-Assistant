/*
 * Browser notifications in the agent console (task 10.3, DESIGN §15.3), only while the
 * agent is Available: a new conversation in the queue, and a wait alert when someone
 * has waited longer than `handover.wait_alert_seconds`. Pure helpers decide what is due;
 * `notify` shows it (if the browser allows notifications).
 */
import type { Waiting } from "./queries";

/** How long someone has waited now, from the server's count when the queue was read. */
export function waitedNow(item: Waiting, readAt: number, now: number): number {
  return item.waited_seconds + Math.max(0, Math.floor((now - readAt) / 1000));
}

/** Conversations in the queue that weren't there before. */
export function newArrivals(items: Waiting[], known: Set<string>): Waiting[] {
  return items.filter((item) => !known.has(item.conversation_id));
}

/** Conversations whose wait passed the limit and that weren't alerted yet. */
export function dueAlerts(
  items: Waiting[],
  readAt: number,
  now: number,
  limitSeconds: number,
  alerted: Set<string>,
): Waiting[] {
  if (limitSeconds <= 0) return [];
  return items.filter(
    (item) =>
      !alerted.has(item.conversation_id) &&
      waitedNow(item, readAt, now) >= limitSeconds,
  );
}

/** "45 s", "3 min", "1 h 5 min". */
export function waitText(seconds: number): string {
  if (seconds < 60) return `${seconds} s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  const rest = minutes % 60;
  return rest
    ? `${Math.floor(minutes / 60)} h ${rest} min`
    : `${minutes / 60} h`;
}

/** Ask once for permission (call it from a click: browsers require one). */
export async function allowNotifications(): Promise<void> {
  if (typeof Notification === "undefined") return;
  if (Notification.permission === "default")
    await Notification.requestPermission().catch(() => undefined);
}

/** Show a notification (no message text in it, only who is waiting). */
export function notify(title: string, body: string): void {
  if (typeof Notification === "undefined") return;
  if (Notification.permission !== "granted") return;
  try {
    new Notification(title, { body, tag: title });
  } catch {
    // Some browsers allow notifications only from a service worker; the page still
    // shows the queue and the wait.
  }
}
