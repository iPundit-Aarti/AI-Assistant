// The Add source wizard (DESIGN §17.3): type -> connect (and test) -> who can see it ->
// personal data policy -> schedule -> review. Steps that don't apply to a type are left
// out (an upload source has no connection and no schedule). The connect step's fields
// come from the connector's settings schema.
import {
  Button,
  Checkbox,
  Input,
  Label,
  PageHeader,
  Skeleton,
  StatusChip,
  api,
  call,
  cn,
} from "@lumen/shared";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { type ReactNode, useState } from "react";

import { type ConnectorType, connectorTypesQuery } from "../queries";
import { type JsonSchema, SchemaForm } from "./SchemaForm";
import { defaultDomains, domainsLeftEmpty, isLive, modeLabel } from "./website";

type Step = "type" | "connect" | "access" | "personal" | "schedule" | "review";
const STEP_TITLES: Record<Step, string> = {
  type: "What do you want to add?",
  connect: "Name and connection",
  access: "Who can see these documents?",
  personal: "Personal data",
  schedule: "When to sync",
  review: "Check and create",
};
const SCHEDULES = [
  { value: "", label: "Only when I click Sync now" },
  { value: "0 */2 * * *", label: "Every 2 hours" },
  { value: "0 2 * * *", label: "Every day at 02:00" },
];
const POLICIES = [
  {
    value: "review",
    label: "Hold for review (recommended)",
    note: "Documents with personal data wait for an admin's decision.",
  },
  {
    value: "redact",
    label: "Replace personal data with labels, then index",
    note: "Names, numbers and addresses become [PERSON], [PHONE] …",
  },
  {
    value: "allow",
    label: "Index as is",
    note: "Only for sources that hold no personal data at all.",
  },
] as const;

type Policy = (typeof POLICIES)[number]["value"];

/** Role keys from "finance, hr" -> ["role:finance", "role:hr"]. */
function roleList(text: string): string[] {
  return text
    .split(",")
    .map((part) => part.trim())
    .filter(Boolean)
    .map((key) => (key.includes(":") ? key : `role:${key}`));
}

export function AddSourcePage() {
  const types = useQuery(connectorTypesQuery);
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [step, setStep] = useState<Step>("type");
  const [type, setType] = useState<ConnectorType | null>(null);
  const [name, setName] = useState("");
  const [config, setConfig] = useState<Record<string, unknown>>({});
  const [secrets, setSecrets] = useState<Record<string, unknown>>({});
  const [everyone, setEveryone] = useState(true);
  const [roles, setRoles] = useState("");
  const [policy, setPolicy] = useState<Policy>("review");
  const [confirmed, setConfirmed] = useState(false);
  const [schedule, setSchedule] = useState("");
  const [trial, setTrial] = useState<{ ok: boolean; message: string } | null>(
    null,
  );

  const steps: Step[] = [
    "type",
    "connect",
    "access",
    "personal",
    // A live website stores nothing, so it has nothing to sync on a schedule.
    ...(type?.can_sync && !isLive(config) ? (["schedule"] as Step[]) : []),
    "review",
  ];
  const index = steps.indexOf(step);
  const access = everyone ? ["everyone"] : roleList(roles);

  const test = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/admin/connector-types/{type_}/test", {
          params: { path: { type_: type?.type ?? "" } },
          body: { config, secrets },
        }),
      ),
    onSuccess: setTrial,
  });
  const create = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/admin/sources", {
          body: {
            type: type?.type ?? "",
            name: name.trim(),
            config,
            secrets,
            default_access: access,
            pii_policy: policy,
            access_mode: "portal_roles",
            confirm_no_personal_data: policy === "allow" && confirmed,
            schedule: isLive(config) ? null : schedule || null,
          },
        }),
      ),
    onSuccess: async (source) => {
      await queryClient.invalidateQueries({ queryKey: ["sources"] });
      await navigate({
        to: "/portal/sources/$sourceId",
        params: { sourceId: source.id },
      });
    },
  });

  const problem: string | null = {
    type: type ? null : "Choose what to add.",
    connect: name.trim() ? null : "Give the source a name.",
    access: everyone || access.length > 0 ? null : "Enter at least one role.",
    personal:
      policy === "allow" && !confirmed
        ? "Confirm that this source has no personal data."
        : null,
    schedule: null,
    review: null,
  }[step];

  return (
    <div className="mx-auto flex max-w-2xl flex-col gap-6">
      <PageHeader
        title="Add a source"
        description={`Step ${index + 1} of ${steps.length}: ${STEP_TITLES[step]}`}
      />
      <form
        className="flex flex-col gap-5 rounded-card border border-border bg-surface-raised p-6"
        onSubmit={(event) => {
          event.preventDefault();
          if (problem) return;
          if (step === "review") create.mutate();
          else setStep(steps[index + 1] ?? "review");
        }}
      >
        <h2 className="text-heading font-semibold">{STEP_TITLES[step]}</h2>

        {step === "type" &&
          (types.isPending ? (
            <Skeleton className="h-24" />
          ) : (
            <Choices name="type" legend="Source type">
              {(types.data ?? []).map((option) => (
                <Choice
                  key={option.type}
                  name="type"
                  checked={type?.type === option.type}
                  onSelect={() => {
                    setType(option);
                    setConfig({});
                    setSecrets({});
                    setTrial(null);
                  }}
                  label={option.display_name}
                  note={
                    option.can_sync
                      ? "Lumen reads it and keeps it up to date."
                      : "You add files and folders by hand."
                  }
                />
              ))}
            </Choices>
          ))}

        {step === "connect" && type && (
          <>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="source-name">Name</Label>
              <Input
                id="source-name"
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="For example: Company handbook"
                required
              />
            </div>
            <SchemaForm
              schema={type.settings_schema as JsonSchema}
              values={config}
              onChange={setConfig}
            />
            {type.type === "website" && <WebsiteHints config={config} />}
            <SchemaForm
              schema={type.secrets_schema as JsonSchema}
              values={secrets}
              onChange={setSecrets}
              secret
            />
            {type.can_sync && (
              <div className="flex flex-wrap items-center gap-3">
                <Button
                  type="button"
                  variant="secondary"
                  loading={test.isPending}
                  onClick={() => test.mutate()}
                >
                  {test.isPending
                    ? "Testing the connection…"
                    : "Test connection"}
                </Button>
                {trial && (
                  <StatusChip tone={trial.ok ? "success" : "danger"}>
                    {trial.message}
                  </StatusChip>
                )}
              </div>
            )}
          </>
        )}

        {step === "access" && (
          <>
            <Choices name="access" legend="Who can see these documents">
              <Choice
                name="access"
                checked={everyone}
                onSelect={() => setEveryone(true)}
                label="Everyone who signs in"
                note="You can still limit folders to roles later."
              />
              <Choice
                name="access"
                checked={!everyone}
                onSelect={() => setEveryone(false)}
                label="Only some roles"
                note="Only people with one of these roles see the documents."
              />
            </Choices>
            {!everyone && (
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="source-roles">Roles</Label>
                <Input
                  id="source-roles"
                  value={roles}
                  onChange={(event) => setRoles(event.target.value)}
                  placeholder="finance, hr"
                  aria-describedby="source-roles-help"
                />
                <p id="source-roles-help" className="text-small text-muted">
                  Role names, separated by commas.
                </p>
              </div>
            )}
          </>
        )}

        {step === "personal" && (
          <>
            <Choices name="policy" legend="When a document holds personal data">
              {POLICIES.map((option) => (
                <Choice
                  key={option.value}
                  name="policy"
                  checked={policy === option.value}
                  onSelect={() => setPolicy(option.value)}
                  label={option.label}
                  note={option.note}
                />
              ))}
            </Choices>
            {policy === "allow" && (
              <div className="flex items-start gap-2">
                <Checkbox
                  id="confirm-no-pii"
                  checked={confirmed}
                  onCheckedChange={(c) => setConfirmed(c === true)}
                />
                <Label htmlFor="confirm-no-pii">
                  I confirm this source has no personal data.
                </Label>
              </div>
            )}
          </>
        )}

        {step === "schedule" && (
          <Choices name="schedule" legend="Sync">
            {SCHEDULES.map((option) => (
              <Choice
                key={option.value}
                name="schedule"
                checked={schedule === option.value}
                onSelect={() => setSchedule(option.value)}
                label={option.label}
              />
            ))}
          </Choices>
        )}

        {step === "review" && type && (
          <dl className="grid grid-cols-[max-content_1fr] gap-x-6 gap-y-2">
            <dt className="text-muted">Type</dt>
            <dd>{type.display_name}</dd>
            <dt className="text-muted">Name</dt>
            <dd>{name}</dd>
            <dt className="text-muted">Who can see it</dt>
            <dd>
              {everyone
                ? "Everyone who signs in"
                : access.map((p) => p.replace("role:", "Role ")).join(", ")}
            </dd>
            {modeLabel(type.type, config) && (
              <>
                <dt className="text-muted">Mode</dt>
                <dd>{modeLabel(type.type, config)}</dd>
                <dt className="text-muted">Allowed domains</dt>
                <dd>
                  {(domainsLeftEmpty(config)
                    ? defaultDomains(config)
                    : (config.allowed_domains as string[])
                  ).join(", ") || "From the start URLs"}
                </dd>
              </>
            )}
            <dt className="text-muted">Personal data</dt>
            <dd>{POLICIES.find((p) => p.value === policy)?.label}</dd>
            {type.can_sync && !isLive(config) && (
              <>
                <dt className="text-muted">Sync</dt>
                <dd>{SCHEDULES.find((s) => s.value === schedule)?.label}</dd>
              </>
            )}
          </dl>
        )}

        {problem && step !== "type" && (
          <p className="text-small text-muted">{problem}</p>
        )}
        <div className="flex justify-between gap-3 border-t border-border pt-4">
          <Button
            type="button"
            variant="ghost"
            disabled={index === 0}
            onClick={() => setStep(steps[index - 1] ?? "type")}
          >
            Back
          </Button>
          {step === "review" ? (
            <Button type="submit" loading={create.isPending}>
              {create.isPending ? "Creating the source…" : "Create source"}
            </Button>
          ) : (
            <Button type="submit" disabled={Boolean(problem)}>
              Next
            </Button>
          )}
        </div>
      </form>
    </div>
  );
}

function Choices({
  legend,
  children,
}: {
  name: string;
  legend: string;
  children: ReactNode;
}) {
  return (
    <fieldset className="flex flex-col gap-2">
      <legend className="sr-only">{legend}</legend>
      {children}
    </fieldset>
  );
}

function Choice({
  name,
  checked,
  onSelect,
  label,
  note,
}: {
  name: string;
  checked: boolean;
  onSelect: () => void;
  label: string;
  note?: string;
}) {
  return (
    <label
      className={cn(
        "flex cursor-pointer items-start gap-3 rounded-control border border-border p-3 hover:bg-surface-hover",
        checked && "border-accent bg-accent-subtle",
      )}
    >
      <input
        type="radio"
        name={name}
        checked={checked}
        onChange={onSelect}
        className="mt-1 accent-[var(--accent)]"
      />
      <span className="flex flex-col gap-0.5">
        <span className="font-medium">{label}</span>
        {note && <span className="text-small text-muted">{note}</span>}
      </span>
    </label>
  );
}

/** What the server will do with what the admin typed (pilot change 2026-12-23). */
function WebsiteHints({ config }: { config: Record<string, unknown> }) {
  const hosts = defaultDomains(config);
  return (
    <div className="flex flex-col gap-2" aria-live="polite">
      {domainsLeftEmpty(config) && hosts.length > 0 && (
        <p className="text-small text-muted">
          Allowed domains left empty: Lumen will read only {hosts.join(", ")}.
        </p>
      )}
      {config.allow_private_network === true && (
        <StatusChip tone="warning">
          Lumen may read addresses inside your network. Use this only for an
          internal site you trust.
        </StatusChip>
      )}
      {isLive(config) && (
        <p className="text-small text-muted">
          Live: no page text is stored and there is no sync schedule. The pages
          are read when someone asks a question.
        </p>
      )}
    </div>
  );
}
