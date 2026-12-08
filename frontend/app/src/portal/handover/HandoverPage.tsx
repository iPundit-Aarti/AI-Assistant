// The portal's Handover page (task 10.4, DESIGN §17.3 Handover, §15): handover on or
// off, when a person is offered (§15.2), business hours, the wait alert, the support
// email for the "leave a message" form, and who the agents are.
import {
  Button,
  Checkbox,
  Input,
  Label,
  PageHeader,
  Skeleton,
  StatusChip,
  Switch,
  api,
  call,
  toast,
} from "@lumen/shared";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { type FormEvent, type ReactNode, useState } from "react";

import { ConfirmDelete } from "../ai-models/ConfirmDelete";
import {
  type Agent,
  type HandoverPage as Page,
  agentsQuery,
  handoverQuery,
} from "../queries";
import { DAYS, type DayRow, badRow, fromHours, toHours } from "./hours";

function Section({
  id,
  title,
  description,
  children,
}: {
  id: string;
  title: string;
  description: string;
  children: ReactNode;
}) {
  return (
    <section
      aria-labelledby={id}
      className="flex flex-col gap-5 rounded-card border border-border bg-surface-raised p-6"
    >
      <div className="flex flex-col gap-1">
        <h2 id={id} className="text-heading font-semibold">
          {title}
        </h2>
        <p className="text-small text-muted">{description}</p>
      </div>
      {children}
    </section>
  );
}

export function HandoverPage() {
  const page = useQuery(handoverQuery);
  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-6">
      <PageHeader
        title="Handover"
        description="When people can talk to someone from support, and who answers."
      />
      {page.isPending ? (
        <Skeleton className="h-40" />
      ) : page.isError ? (
        <p role="alert" className="text-danger-text">
          The handover settings could not be loaded: {page.error.message}
        </p>
      ) : (
        <>
          <Status page={page.data} />
          {/* Remount when the saved settings change, so the form starts from them. */}
          <SettingsForm
            key={JSON.stringify(page.data.settings)}
            saved={page.data}
          />
        </>
      )}
      <Agents />
    </div>
  );
}

// --- Right now --------------------------------------------------------------------------

function Status({ page }: { page: Page }) {
  const { settings } = page;
  return (
    <div
      aria-label="Handover right now"
      role="group"
      className="flex flex-wrap gap-2"
    >
      {!settings.enabled ? (
        <StatusChip tone="neutral">Handover is off</StatusChip>
      ) : (
        <>
          <StatusChip tone={page.open_now ? "success" : "neutral"}>
            {page.open_now ? "Inside business hours" : "Outside business hours"}
          </StatusChip>
          <StatusChip tone={page.agents_available ? "success" : "warning"}>
            {page.agents_available
              ? "An agent is available"
              : "No agent is available"}
          </StatusChip>
          <StatusChip
            tone={
              page.email_ready && settings.support_email ? "success" : "warning"
            }
          >
            {page.email_ready && settings.support_email
              ? "Messages for support are emailed"
              : "Leaving a message isn't set up"}
          </StatusChip>
        </>
      )}
    </div>
  );
}

// --- Settings ---------------------------------------------------------------------------

/** A whole number from a field, or null when it's not one or out of range. */
function whole(value: string, max: number): number | null {
  if (!/^\d+$/.test(value.trim())) return null;
  const number = Number(value);
  return number <= max ? number : null;
}

function NumberField({
  id,
  label,
  help,
  value,
  max,
  onChange,
}: {
  id: string;
  label: string;
  help: string;
  value: string;
  max: number;
  onChange: (value: string) => void;
}) {
  const valid = whole(value, max) !== null;
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      <Input
        id={id}
        inputMode="numeric"
        value={value}
        className="w-32"
        aria-invalid={!valid || undefined}
        aria-describedby={`${id}-help`}
        onChange={(event) => onChange(event.target.value)}
      />
      <p
        id={`${id}-help`}
        className={
          valid ? "text-small text-muted" : "text-small text-danger-text"
        }
      >
        {help} A whole number from 0 to {max}.
      </p>
    </div>
  );
}

const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

function SettingsForm({ saved }: { saved: Page }) {
  const queryClient = useQueryClient();
  const s = saved.settings;
  const [enabled, setEnabled] = useState(s.enabled);
  const [auto, setAuto] = useState(s.auto);
  const [timeLimit, setTimeLimit] = useState(String(s.time_limit_minutes));
  const [lowConfidence, setLowConfidence] = useState(
    String(s.low_confidence_count),
  );
  const [thumbsDown, setThumbsDown] = useState(String(s.thumbs_down_count));
  const [waitAlert, setWaitAlert] = useState(String(s.wait_alert_seconds));
  const [hours, setHours] = useState(() => fromHours(s.hours));
  const [supportEmail, setSupportEmail] = useState(s.support_email);

  const numbers = {
    time_limit_minutes: whole(timeLimit, 1440),
    low_confidence_count: whole(lowConfidence, 20),
    thumbs_down_count: whole(thumbsDown, 20),
    wait_alert_seconds: whole(waitAlert, 86400),
  };
  const numbersValid = Object.values(numbers).every((value) => value !== null);
  const emailValid =
    supportEmail.trim() === "" || EMAIL.test(supportEmail.trim());
  const hoursValid =
    hours.always ||
    (hours.timezone.trim() !== "" && !hours.days.some((row) => badRow(row)));

  function setDay(index: number, change: Partial<DayRow>) {
    setHours((current) => ({
      ...current,
      days: current.days.map((row, at) =>
        at === index ? { ...row, ...change } : row,
      ),
    }));
  }

  const save = useMutation({
    mutationFn: () =>
      call(
        api.PUT("/api/admin/handover", {
          body: {
            enabled,
            auto,
            time_limit_minutes: numbers.time_limit_minutes ?? 0,
            low_confidence_count: numbers.low_confidence_count ?? 0,
            thumbs_down_count: numbers.thumbs_down_count ?? 0,
            wait_alert_seconds: numbers.wait_alert_seconds ?? 0,
            hours: toHours(hours),
            support_email: supportEmail.trim(),
          },
        }),
      ),
    onSuccess: (result) => {
      queryClient.setQueryData(handoverQuery.queryKey, result);
      toast.success("Handover settings saved.");
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    save.mutate();
  }

  return (
    <form
      className="flex flex-col gap-6"
      onSubmit={submit}
      aria-label="Handover settings"
    >
      <Section
        id="handover-switch-heading"
        title="Talking to a person"
        description="People can ask for someone from support in the chat. Each widget can also turn it off for itself."
      >
        <div className="flex items-center gap-3">
          <Switch
            id="handover-enabled"
            checked={enabled}
            onCheckedChange={setEnabled}
          />
          <Label htmlFor="handover-enabled">Let people ask for a person</Label>
        </div>
        <div className="flex items-start gap-3">
          <Switch
            id="handover-auto"
            checked={auto}
            onCheckedChange={setAuto}
            aria-describedby="handover-auto-help"
          />
          <div className="flex flex-col gap-0.5">
            <Label htmlFor="handover-auto">
              Ask for a person straight away when a rule below applies
            </Label>
            <p id="handover-auto-help" className="text-small text-muted">
              Off: the chat offers a person and they choose.
            </p>
          </div>
        </div>
      </Section>

      <Section
        id="handover-rules-heading"
        title="When a person is offered"
        description="Besides people asking themselves. 0 turns a rule off."
      >
        <div className="grid gap-5 md:grid-cols-3">
          <NumberField
            id="handover-time-limit"
            label="Unresolved for (minutes)"
            help="No thumbs-up and still asking after this long."
            value={timeLimit}
            max={1440}
            onChange={setTimeLimit}
          />
          <NumberField
            id="handover-low-confidence"
            label="Unsure answers in a row"
            help="Answers the assistant wasn't sure about."
            value={lowConfidence}
            max={20}
            onChange={setLowConfidence}
          />
          <NumberField
            id="handover-thumbs-down"
            label="Thumbs-down in a conversation"
            help="Answers marked as not helpful."
            value={thumbsDown}
            max={20}
            onChange={setThumbsDown}
          />
        </div>
      </Section>

      <Section
        id="handover-hours-heading"
        title="Business hours"
        description="Outside these hours, or when no agent is Available, people can leave a message for support instead."
      >
        <div className="flex items-center gap-3">
          <Switch
            id="handover-always"
            checked={hours.always}
            onCheckedChange={(always) =>
              setHours((current) => ({ ...current, always }))
            }
          />
          <Label htmlFor="handover-always">Always open</Label>
        </div>
        {!hours.always && (
          <>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="handover-timezone">Time zone</Label>
              <Input
                id="handover-timezone"
                value={hours.timezone}
                className="w-64"
                aria-describedby="handover-timezone-help"
                onChange={(event) =>
                  setHours((current) => ({
                    ...current,
                    timezone: event.target.value,
                  }))
                }
              />
              <p id="handover-timezone-help" className="text-small text-muted">
                Like Asia/Kolkata, Europe/London or UTC.
              </p>
            </div>
            <fieldset className="flex flex-col gap-3">
              <legend className="mb-2 font-medium">Open days</legend>
              {hours.days.map((row, index) => {
                const label = DAYS[index]?.label ?? row.day;
                const bad = badRow(row);
                return (
                  <div
                    key={row.day}
                    className="flex flex-wrap items-center gap-3"
                  >
                    <div className="flex w-36 items-center gap-2">
                      <Checkbox
                        id={`handover-day-${row.day}`}
                        checked={row.open}
                        onCheckedChange={(open) =>
                          setDay(index, { open: open === true })
                        }
                      />
                      <Label htmlFor={`handover-day-${row.day}`}>{label}</Label>
                    </div>
                    {row.open ? (
                      <>
                        <Input
                          type="time"
                          aria-label={`${label} opens at`}
                          value={row.start}
                          className="w-32"
                          aria-invalid={bad || undefined}
                          onChange={(event) =>
                            setDay(index, { start: event.target.value })
                          }
                        />
                        <span aria-hidden="true">to</span>
                        <Input
                          type="time"
                          aria-label={`${label} closes at`}
                          value={row.end}
                          className="w-32"
                          aria-invalid={bad || undefined}
                          onChange={(event) =>
                            setDay(index, { end: event.target.value })
                          }
                        />
                        {bad && (
                          <span className="text-small text-danger-text">
                            Closing must be after opening.
                          </span>
                        )}
                      </>
                    ) : (
                      <span className="text-small text-muted">Closed</span>
                    )}
                  </div>
                );
              })}
            </fieldset>
          </>
        )}
      </Section>

      <Section
        id="handover-waiting-heading"
        title="Waiting and messages for support"
        description="What happens when nobody picks a conversation, and where left messages go."
      >
        <NumberField
          id="handover-wait-alert"
          label="Alert agents after (seconds)"
          help="Available agents get a notification and the person is offered the message form."
          value={waitAlert}
          max={86400}
          onChange={setWaitAlert}
        />
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="handover-support-email">Support email</Label>
          <Input
            id="handover-support-email"
            type="email"
            value={supportEmail}
            maxLength={254}
            placeholder="support@example.com"
            className="max-w-md"
            aria-invalid={!emailValid || undefined}
            aria-describedby="handover-support-email-help"
            onChange={(event) => setSupportEmail(event.target.value)}
          />
          <p
            id="handover-support-email-help"
            className={
              emailValid
                ? "text-small text-muted"
                : "text-small text-danger-text"
            }
          >
            Messages people leave are sent here, with their address to reply to.
            Empty: people can't leave a message.
          </p>
          {!saved.email_ready && (
            <p className="text-small text-warning-text">
              Email isn't set up yet. Turn it on under{" "}
              <Link to="/portal/settings" className="underline">
                Settings
              </Link>{" "}
              so messages can be sent.
            </p>
          )}
        </div>
      </Section>

      {save.isError && (
        <p role="alert" className="text-danger-text">
          The handover settings could not be saved: {save.error.message}
        </p>
      )}
      <Button
        type="submit"
        className="self-start"
        disabled={!numbersValid || !emailValid || !hoursValid}
        loading={save.isPending}
      >
        Save handover settings
      </Button>
    </form>
  );
}

// --- Agents -----------------------------------------------------------------------------

function Agents() {
  const queryClient = useQueryClient();
  const agents = useQuery(agentsQuery);
  const [email, setEmail] = useState("");

  const refresh = () =>
    void queryClient.invalidateQueries({ queryKey: ["handover"] });

  const add = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/admin/handover/agents", {
          body: { email: email.trim() },
        }),
      ),
    onSuccess: (agent) => {
      setEmail("");
      refresh();
      toast.success(`${agent.display_name ?? agent.email} is now an agent.`);
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    add.mutate();
  }

  return (
    <Section
      id="handover-agents-heading"
      title="Agents"
      description="People who answer in the agent console. They set themselves Available there."
    >
      {agents.isPending ? (
        <Skeleton className="h-16" />
      ) : agents.data && agents.data.length > 0 ? (
        <ul
          aria-label="Agents"
          className="flex flex-col divide-y divide-border"
        >
          {agents.data.map((agent) => (
            <AgentRow key={agent.id} agent={agent} onRemoved={refresh} />
          ))}
        </ul>
      ) : (
        <p className="text-muted">
          No agents yet. Without one, people can only leave a message.
        </p>
      )}
      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={submit}
        aria-label="Add an agent"
      >
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="handover-agent-email">Add an agent by email</Label>
          <Input
            id="handover-agent-email"
            type="email"
            value={email}
            maxLength={254}
            className="w-80"
            aria-describedby="handover-agent-email-help"
            onChange={(event) => setEmail(event.target.value)}
          />
        </div>
        <Button
          type="submit"
          variant="secondary"
          disabled={!EMAIL.test(email.trim())}
          loading={add.isPending}
        >
          Add agent
        </Button>
        <p
          id="handover-agent-email-help"
          className="w-full text-small text-muted"
        >
          They must have signed in to Lumen once.
        </p>
      </form>
      {add.isError && (
        <p role="alert" className="text-danger-text">
          {add.error.message}
        </p>
      )}
    </Section>
  );
}

function AgentRow({
  agent,
  onRemoved,
}: {
  agent: Agent;
  onRemoved: () => void;
}) {
  const name = agent.display_name ?? agent.email;
  const remove = useMutation({
    mutationFn: () =>
      call(
        api.DELETE("/api/admin/handover/agents/{user_id}", {
          params: { path: { user_id: agent.id } },
        }),
      ),
    onSuccess: () => {
      onRemoved();
      toast.success(`${name} is no longer an agent.`);
    },
  });
  return (
    <li className="flex flex-wrap items-center justify-between gap-3 py-3">
      <div className="flex flex-col">
        <span className="font-medium">{name}</span>
        {agent.display_name && (
          <span className="text-small text-muted">{agent.email}</span>
        )}
      </div>
      <div className="flex items-center gap-3">
        <StatusChip
          tone={agent.agent_status === "available" ? "success" : "neutral"}
        >
          {agent.agent_status === "available" ? "Available" : "Away"}
        </StatusChip>
        <ConfirmDelete
          title={`Stop ${name} being an agent?`}
          label="Remove"
          description="They leave the agent console. Conversations they are answering stay with them until they return or close them."
          pending={remove.isPending}
          onConfirm={(close) => remove.mutate(undefined, { onSuccess: close })}
        />
      </div>
    </li>
  );
}
