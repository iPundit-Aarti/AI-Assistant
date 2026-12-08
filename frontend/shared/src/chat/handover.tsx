/*
 * Talking to a person, under the thread (tasks 10.3 and 10.4, DESIGN §15, §17.2):
 * - with the assistant: the "Talk to a person" button;
 * - waiting: "Connecting you with a person. Usual wait about 2 minutes." and Cancel;
 *   after the wait alert (`wait_alert_seconds`), an updated message and, when set up,
 *   "Leave a message";
 * - nobody can join (outside business hours, no agent Available): say so, and offer the
 *   "leave a message" form when email to support is set up;
 * - with a person: who it is.
 */
import { UserRound } from "lucide-react";
import { type FormEvent, useEffect, useId, useState } from "react";

import { ApiError } from "../api";
import { Button, Input, Label, Textarea } from "../ui";
import type { Desk } from "./state";

const MAX_MESSAGE = 4000;
const TICK_MS = 5000;

/** The waiting message (§17.2), before and after the wait alert. */
export function waitText(
  usualWaitMinutes: number | null | undefined,
  overdue: boolean,
): string {
  if (overdue)
    return "Everyone in support is still busy. You can keep waiting, or leave a message.";
  if (!usualWaitMinutes)
    return "Connecting you with a person. Someone will be with you soon.";
  const minutes =
    usualWaitMinutes === 1 ? "1 minute" : `${usualWaitMinutes} minutes`;
  return `Connecting you with a person. Usual wait about ${minutes}.`;
}

/** Why nobody can join now. */
export function nobodyText(reason: string | null): string {
  return reason === "outside_hours"
    ? "No one from support is available right now: it’s outside support hours."
    : "No one from support is available right now.";
}

/** True once the person has waited longer than the wait alert. */
function useOverdue(since: string | null | undefined, alertSeconds: number) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!since) return;
    const timer = window.setInterval(() => setNow(Date.now()), TICK_MS);
    return () => window.clearInterval(timer);
  }, [since]);
  if (!since || alertSeconds <= 0) return false;
  return now - new Date(since).getTime() >= alertSeconds * 1000;
}

/** The "leave a message" form: where support should answer, and the message. */
export function LeaveMessageForm({
  defaultEmail,
  onSend,
  onClose,
}: {
  defaultEmail: string | null;
  onSend: (email: string, message: string) => Promise<void>;
  onClose?: () => void;
}) {
  const id = useId();
  const [email, setEmail] = useState(defaultEmail ?? "");
  const [message, setMessage] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSending(true);
    setError(null);
    try {
      await onSend(email.trim(), message.trim());
    } catch (failed) {
      setError(
        failed instanceof ApiError
          ? failed.message
          : "Your message couldn't be sent. Please try again.",
      );
    } finally {
      setSending(false);
    }
  }

  return (
    <form
      className="flex w-full flex-col gap-3"
      aria-label="Leave a message for support"
      onSubmit={(event) => void submit(event)}
    >
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={`${id}-email`}>Your email</Label>
        <Input
          id={`${id}-email`}
          type="email"
          autoComplete="email"
          required
          maxLength={254}
          value={email}
          onChange={(event) => setEmail(event.target.value)}
        />
      </div>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={`${id}-message`}>Your message</Label>
        <Textarea
          id={`${id}-message`}
          required
          rows={4}
          maxLength={MAX_MESSAGE}
          placeholder="What do you need help with?"
          value={message}
          onChange={(event) => setMessage(event.target.value)}
        />
      </div>
      {error && (
        <p className="text-small text-danger-text" role="alert">
          {error}
        </p>
      )}
      <div className="flex gap-2">
        <Button
          type="submit"
          size="sm"
          disabled={sending || !email.trim() || !message.trim()}
        >
          {sending ? "Sending…" : "Send message"}
        </Button>
        {onClose && (
          <Button type="button" size="sm" variant="ghost" onClick={onClose}>
            Not now
          </Button>
        )}
      </div>
    </form>
  );
}

export interface HandoverBarProps {
  state: string;
  agentName: string | null;
  desk?: Desk;
  onRequestHuman?: () => void;
  onCancel?: () => void;
  onLeaveMessage?: (email: string, message: string) => Promise<void>;
}

/** Under the thread: who handles the conversation, and what the person can do. */
export function HandoverBar({
  state,
  agentName,
  desk,
  onRequestHuman,
  onCancel,
  onLeaveMessage,
}: HandoverBarProps) {
  const info = desk?.info ?? null;
  const overdue = useOverdue(
    state === "waiting_for_agent" ? info?.waiting_since : null,
    info?.wait_alert_seconds ?? 0,
  );
  const [formOpen, setFormOpen] = useState(false);
  const canLeave = Boolean(info?.can_leave_message && onLeaveMessage);

  if (state === "with_agent") {
    return (
      <p className="text-small text-muted" role="status">
        You’re talking to {agentName ?? "a person from support"}.
      </p>
    );
  }

  if (desk?.sentTo) {
    return (
      <p className="text-small text-muted" role="status">
        Thanks, your message was sent. Support will answer you at {desk.sentTo}.
      </p>
    );
  }

  const form =
    canLeave && onLeaveMessage ? (
      <LeaveMessageForm
        defaultEmail={info?.contact_email ?? null}
        onSend={onLeaveMessage}
        onClose={
          state === "waiting_for_agent" ? () => setFormOpen(false) : undefined
        }
      />
    ) : null;

  if (state === "waiting_for_agent") {
    return (
      <div className="flex w-full flex-col gap-2">
        <p className="text-small text-muted" role="status">
          {waitText(info?.usual_wait_minutes, overdue)}
        </p>
        {formOpen && form}
        <div className="flex gap-2">
          {overdue && canLeave && !formOpen && (
            <Button
              size="sm"
              variant="secondary"
              onClick={() => setFormOpen(true)}
            >
              Leave a message
            </Button>
          )}
          {onCancel && (
            <Button size="sm" variant="ghost" onClick={onCancel}>
              Cancel
            </Button>
          )}
        </div>
      </div>
    );
  }

  if (state !== "bot" || !onRequestHuman) return null;
  const talk = (
    <Button
      size="sm"
      variant="ghost"
      className="self-start"
      onClick={onRequestHuman}
    >
      <UserRound aria-hidden="true" />
      Talk to a person
    </Button>
  );
  if (!desk?.nobody) return talk;
  return (
    <div className="flex w-full flex-col gap-3 rounded-card border border-border bg-surface-raised p-3">
      <p className="font-medium" role="status">
        {nobodyText(desk.nobody)}
      </p>
      {form ?? <p className="text-small text-muted">Please try again later.</p>}
      {talk}
    </div>
  );
}
