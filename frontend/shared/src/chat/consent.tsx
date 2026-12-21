// The memory consent card (task 9.1, DESIGN §14.1): shown above the input the first time
// a person chats and whenever the policy text changes. Two switches, both off by
// default; saving with both off is an answer too. Shared by the web chat and the widget.
import { Bookmark } from "lucide-react";
import { useEffect, useState } from "react";

import { ApiError } from "../api";
import { Button, Label, Switch } from "../ui";
import {
  type Consent,
  type ConsentChoice,
  getConsent,
  saveConsent,
} from "./client";

export const CONSENT_CATEGORIES: {
  key: keyof ConsentChoice;
  label: string;
  help: string;
}[] = [
  {
    key: "preferences",
    label: "Preferences",
    help: "The language, answer length and format you like.",
  },
  {
    key: "work_context",
    label: "Work context",
    help: "Your team, projects and the tools you use.",
  },
];

/** The two memory switches with their explanations. */
export function ConsentSwitches({
  idPrefix,
  choice,
  onChange,
  disabled,
}: {
  idPrefix: string;
  choice: ConsentChoice;
  onChange: (choice: ConsentChoice) => void;
  disabled?: boolean;
}) {
  return (
    <div className="flex flex-col gap-3">
      {CONSENT_CATEGORIES.map(({ key, label, help }) => (
        <div key={key} className="flex items-start gap-3">
          <Switch
            id={`${idPrefix}-${key}`}
            checked={choice[key]}
            disabled={disabled}
            aria-describedby={`${idPrefix}-${key}-help`}
            onCheckedChange={(on) => onChange({ ...choice, [key]: on })}
          />
          <div className="flex flex-col gap-0.5">
            <Label htmlFor={`${idPrefix}-${key}`}>
              Remember my {label.toLowerCase()}
            </Label>
            <p id={`${idPrefix}-${key}-help`} className="text-small text-muted">
              {help}
            </p>
          </div>
        </div>
      ))}
    </div>
  );
}

export interface ConsentCardProps {
  consent: Consent;
  onSave: (choice: ConsentChoice) => Promise<void>;
  /** Where the person's settings page is (the web app; the widget has none). */
  settingsHref?: string;
}

/** The card itself: the policy text, the switches and "Save my choice". */
export function ConsentCard({
  consent,
  onSave,
  settingsHref,
}: ConsentCardProps) {
  const [choice, setChoice] = useState<ConsentChoice>({
    preferences: false,
    work_context: false,
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save() {
    setSaving(true);
    setError(null);
    try {
      await onSave(choice);
    } catch (problem) {
      setError(
        problem instanceof Error
          ? `Your choice could not be saved: ${problem.message}`
          : "Your choice could not be saved. Try again.",
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <section
      className="mx-auto flex w-full max-w-[760px] items-start gap-3 rounded-card border border-border bg-surface-raised p-3"
      aria-labelledby="consent-title"
    >
      <Bookmark
        className="mt-0.5 size-4 shrink-0 text-muted"
        aria-hidden="true"
      />
      <div className="flex min-w-0 flex-col gap-3">
        <div className="flex flex-col gap-1">
          <h2 id="consent-title" className="font-medium">
            Should the assistant remember things about you?
          </h2>
          <p className="text-small whitespace-pre-wrap text-muted">
            {consent.policy_text}
          </p>
        </div>
        <ConsentSwitches
          idPrefix="consent"
          choice={choice}
          onChange={setChoice}
        />
        {error && (
          <p role="alert" className="text-small text-danger-text">
            {error}
          </p>
        )}
        <div className="flex flex-wrap items-center gap-3">
          <Button size="sm" loading={saving} onClick={() => void save()}>
            Save my choice
          </Button>
          {settingsHref && (
            <a
              href={settingsHref}
              className="text-small text-accent-text underline-offset-2 hover:underline"
            >
              Change it later in your settings
            </a>
          )}
        </div>
      </div>
    </section>
  );
}

/** Loads the person's consent and shows the card while an answer is needed. Shows
 *  nothing when memory isn't available (switched off, anonymous visitors) or the
 *  consent can't be read. */
export function ConsentPrompt({ settingsHref }: { settingsHref?: string }) {
  const [consent, setConsent] = useState<Consent | null>(null);
  const [reloads, setReloads] = useState(0);

  useEffect(() => {
    let current = true;
    getConsent().then(
      (loaded) => current && setConsent(loaded),
      () => current && setConsent(null),
    );
    return () => {
      current = false;
    };
  }, [reloads]);

  if (!consent?.available || !consent.needs_answer) return null;

  async function save(choice: ConsentChoice) {
    if (!consent) return;
    try {
      setConsent(await saveConsent(choice, consent.policy_version));
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        setReloads((n) => n + 1); // the text changed: show the new one
        throw new Error("The text changed. Read it again and choose.", {
          cause: error,
        });
      }
      throw error;
    }
  }

  return (
    <ConsentCard
      key={consent.policy_version}
      consent={consent}
      onSave={save}
      settingsHref={settingsHref}
    />
  );
}
