// General settings (DESIGN §17.3 Settings, task 6.2): the assistant's names, tone and
// greeting; outgoing email (SMTP); retention periods; the memory policy text (task 9.1).
// Each section saves on its own.
import {
  Button,
  Checkbox,
  Input,
  Label,
  Skeleton,
  Switch,
  Textarea,
  api,
  call,
  toast,
} from "@lumen/shared";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, type ReactNode, useState } from "react";

import {
  type AssistantSettings,
  type EmailSettings,
  type MemoryPolicy,
  type RetentionSettings,
  assistantSettingsQuery,
  emailSettingsQuery,
  memoryPolicyQuery,
  retentionSettingsQuery,
} from "./queries";

const SELECT =
  "min-h-10 rounded-control border border-border bg-surface px-3 py-2 text-text";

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

function Loading<T>({
  query,
  what,
  children,
}: {
  query: { isPending: boolean; isError: boolean; data: T | undefined };
  what: string;
  children: (data: T) => ReactNode;
}) {
  if (query.isPending) return <Skeleton className="h-32" />;
  if (query.isError || query.data === undefined)
    return (
      <p role="alert">{what} could not be loaded. Refresh and try again.</p>
    );
  return <>{children(query.data)}</>;
}

export function GeneralSettings() {
  const assistant = useQuery(assistantSettingsQuery);
  const email = useQuery(emailSettingsQuery);
  const retention = useQuery(retentionSettingsQuery);
  const memoryPolicy = useQuery(memoryPolicyQuery);
  return (
    <>
      <Section
        id="assistant-heading"
        title="Assistant"
        description="The names the assistant uses, its tone, and the greeting and suggested questions people see before they ask anything."
      >
        <Loading query={assistant} what="The assistant">
          {(data) => <AssistantForm saved={data} />}
        </Loading>
      </Section>
      <Section
        id="email-heading"
        title="Email (SMTP)"
        description="Used for messages left outside business hours. The password is stored encrypted and never shown again."
      >
        <Loading query={email} what="Email settings">
          {(data) => <EmailForm saved={data} />}
        </Loading>
      </Section>
      <Section
        id="retention-heading"
        title="Retention"
        description="How long conversations, files attached in chat and audit entries are kept."
      >
        <Loading query={retention} what="Retention">
          {(data) => <RetentionForm saved={data} />}
        </Loading>
      </Section>
      <Section
        id="memory-policy-heading"
        title="Memory policy"
        description="The text people read before they choose what the assistant may remember about them."
      >
        <Loading query={memoryPolicy} what="The memory policy">
          {(data) => <MemoryPolicyForm key={data.version} saved={data} />}
        </Loading>
      </Section>
    </>
  );
}

// --- Assistant -----------------------------------------------------------------------

// As the server checks them (task 6.1).
const MAX_SUGGESTED_QUESTIONS = 4;
const MAX_QUESTION_CHARACTERS = 150;

function AssistantForm({ saved }: { saved: AssistantSettings }) {
  const queryClient = useQueryClient();
  const [assistantName, setAssistantName] = useState(saved.assistant_name);
  const [companyName, setCompanyName] = useState(saved.company_name);
  const [tone, setTone] = useState(saved.tone ?? "");
  const [greeting, setGreeting] = useState(saved.greeting ?? "");
  const [suggestions, setSuggestions] = useState(
    (saved.suggested_questions ?? []).join("\n"),
  );
  const questions = suggestions
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
  const tooManyQuestions =
    questions.length > MAX_SUGGESTED_QUESTIONS ||
    questions.some((question) => question.length > MAX_QUESTION_CHARACTERS);
  const preview = greeting
    .replaceAll("{assistant_name}", assistantName)
    .replaceAll("{company_name}", companyName);

  const save = useMutation({
    mutationFn: () =>
      call(
        api.PUT("/api/admin/settings/assistant", {
          body: {
            assistant_name: assistantName,
            company_name: companyName,
            tone,
            greeting,
            suggested_questions: questions,
          },
        }),
      ),
    onSuccess: (result) => {
      queryClient.setQueryData(assistantSettingsQuery.queryKey, result);
      toast.success("Assistant settings saved.");
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    save.mutate();
  }

  return (
    <form className="flex flex-col gap-5" onSubmit={submit}>
      <div className="grid gap-5 md:grid-cols-2">
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="assistant-name">Assistant name</Label>
          <Input
            id="assistant-name"
            value={assistantName}
            maxLength={60}
            onChange={(event) => setAssistantName(event.target.value)}
          />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="company-name">Company name</Label>
          <Input
            id="company-name"
            value={companyName}
            maxLength={100}
            onChange={(event) => setCompanyName(event.target.value)}
          />
        </div>
      </div>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="assistant-tone">Tone (optional)</Label>
        <Textarea
          id="assistant-tone"
          value={tone}
          maxLength={500}
          placeholder="Be friendly and brief."
          aria-describedby="assistant-tone-help"
          onChange={(event) => setTone(event.target.value)}
        />
        <p id="assistant-tone-help" className="text-small text-muted">
          Added to the assistant's instructions. It can't change the rules about
          sources and access.
        </p>
      </div>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="assistant-greeting">Greeting</Label>
        <Textarea
          id="assistant-greeting"
          value={greeting}
          maxLength={500}
          aria-describedby="assistant-greeting-help"
          onChange={(event) => setGreeting(event.target.value)}
        />
        <p id="assistant-greeting-help" className="text-small text-muted">
          {"{assistant_name}"} and {"{company_name}"} are filled in. Preview:{" "}
          <span className="text-text">{preview}</span>
        </p>
      </div>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="assistant-suggestions">
          Suggested questions (optional)
        </Label>
        <Textarea
          id="assistant-suggestions"
          value={suggestions}
          placeholder={"How many days of leave do I get?\nWho approves travel?"}
          aria-describedby="assistant-suggestions-help"
          aria-invalid={tooManyQuestions || undefined}
          onChange={(event) => setSuggestions(event.target.value)}
        />
        <p
          id="assistant-suggestions-help"
          className={
            tooManyQuestions
              ? "text-small text-danger-text"
              : "text-small text-muted"
          }
        >
          One question per line, up to {MAX_SUGGESTED_QUESTIONS}, each at most{" "}
          {MAX_QUESTION_CHARACTERS} characters. People can click them on an
          empty chat. Leave empty to show a few general examples.
        </p>
      </div>
      {save.isError && (
        <p role="alert" className="text-danger-text">
          The assistant settings could not be saved: {save.error.message}
        </p>
      )}
      <Button
        type="submit"
        className="self-start"
        disabled={
          !assistantName.trim() ||
          !companyName.trim() ||
          !greeting.trim() ||
          tooManyQuestions
        }
        loading={save.isPending}
      >
        Save assistant
      </Button>
    </form>
  );
}

// --- Email -----------------------------------------------------------------------------

function EmailForm({ saved }: { saved: EmailSettings }) {
  const queryClient = useQueryClient();
  const [enabled, setEnabled] = useState(saved.enabled);
  const [host, setHost] = useState(saved.host);
  const [port, setPort] = useState(String(saved.port));
  const [security, setSecurity] = useState(saved.security);
  const [username, setUsername] = useState(saved.username);
  const [fromAddress, setFromAddress] = useState(saved.from_address);
  const [password, setPassword] = useState("");
  const [clearPassword, setClearPassword] = useState(false);
  const [testTo, setTestTo] = useState("");

  const save = useMutation({
    mutationFn: () =>
      call(
        api.PUT("/api/admin/settings/email", {
          body: {
            enabled,
            host,
            port: Number(port),
            security,
            username,
            from_address: fromAddress.trim() || null,
            password: password || null,
            clear_password: clearPassword,
          },
        }),
      ),
    onSuccess: (result) => {
      queryClient.setQueryData(emailSettingsQuery.queryKey, result);
      setPassword("");
      setClearPassword(false);
      toast.success("Email settings saved.");
    },
  });
  const test = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/admin/settings/email/test", {
          body: { to: testTo.trim() },
        }),
      ),
    onSuccess: (result) =>
      toast.success(`Test email sent to ${result.sent_to}.`),
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    save.mutate();
  }

  return (
    <div className="flex flex-col gap-5">
      <form className="flex flex-col gap-5" onSubmit={submit}>
        <div className="flex items-center gap-3">
          <Switch
            id="email-enabled"
            checked={enabled}
            onCheckedChange={setEnabled}
          />
          <Label htmlFor="email-enabled">Send email</Label>
        </div>
        <div className="grid gap-5 md:grid-cols-3">
          <div className="flex flex-col gap-1.5 md:col-span-2">
            <Label htmlFor="email-host">Server</Label>
            <Input
              id="email-host"
              value={host}
              placeholder="smtp.example.com"
              onChange={(event) => setHost(event.target.value)}
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="email-port">Port</Label>
            <Input
              id="email-port"
              type="number"
              min={1}
              max={65535}
              value={port}
              onChange={(event) => setPort(event.target.value)}
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="email-security">Encryption</Label>
            <select
              id="email-security"
              className={SELECT}
              value={security}
              onChange={(event) =>
                setSecurity(event.target.value as EmailSettings["security"])
              }
            >
              <option value="starttls">STARTTLS (usually port 587)</option>
              <option value="tls">TLS (usually port 465)</option>
              <option value="none">None (internal servers only)</option>
            </select>
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="email-username">User name</Label>
            <Input
              id="email-username"
              autoComplete="off"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="email-password">Password</Label>
            <Input
              id="email-password"
              type="password"
              autoComplete="new-password"
              value={password}
              disabled={clearPassword}
              placeholder={
                saved.has_password ? "Saved. Leave blank to keep it." : ""
              }
              onChange={(event) => setPassword(event.target.value)}
            />
          </div>
          <div className="flex flex-col gap-1.5 md:col-span-3">
            <Label htmlFor="email-from">Sender address</Label>
            <Input
              id="email-from"
              type="email"
              value={fromAddress}
              placeholder="assistant@example.com"
              onChange={(event) => setFromAddress(event.target.value)}
            />
          </div>
        </div>
        {saved.has_password && (
          <div className="flex items-center gap-2">
            <Checkbox
              id="email-clear-password"
              checked={clearPassword}
              onCheckedChange={(checked) => setClearPassword(checked === true)}
            />
            <Label htmlFor="email-clear-password">
              Remove the saved password
            </Label>
          </div>
        )}
        {save.isError && (
          <p role="alert" className="text-danger-text">
            The email settings could not be saved: {save.error.message}
          </p>
        )}
        <Button type="submit" className="self-start" loading={save.isPending}>
          Save email settings
        </Button>
      </form>
      <form
        aria-label="Send a test email"
        className="flex flex-wrap items-end gap-2 border-t border-border pt-5"
        onSubmit={(event) => {
          event.preventDefault();
          if (testTo.trim()) test.mutate();
        }}
      >
        <div className="flex flex-col gap-1">
          <Label htmlFor="email-test-to">Send a test email to</Label>
          <Input
            id="email-test-to"
            type="email"
            value={testTo}
            onChange={(event) => setTestTo(event.target.value)}
          />
        </div>
        <Button
          type="submit"
          variant="secondary"
          disabled={!testTo.trim() || !saved.enabled}
          loading={test.isPending}
        >
          Send test email
        </Button>
        {test.isError && (
          <p role="alert" className="w-full text-danger-text">
            {test.error.message}
          </p>
        )}
        {!saved.enabled && (
          <p className="w-full text-small text-muted">
            Turn email on and save first.
          </p>
        )}
      </form>
    </div>
  );
}

// --- Retention ---------------------------------------------------------------------------

function RetentionForm({ saved }: { saved: RetentionSettings }) {
  const queryClient = useQueryClient();
  const [conversations, setConversations] = useState(
    String(saved.conversations_days ?? 365),
  );
  const [chatFiles, setChatFiles] = useState(
    String(saved.chat_files_days ?? 30),
  );
  const [auditDays, setAuditDays] = useState(String(saved.audit_days ?? 730));
  const save = useMutation({
    mutationFn: () =>
      call(
        api.PUT("/api/admin/settings/retention", {
          body: {
            conversations_days: Number(conversations),
            chat_files_days: Number(chatFiles),
            audit_days: Number(auditDays),
          },
        }),
      ),
    onSuccess: (result) => {
      queryClient.setQueryData(retentionSettingsQuery.queryKey, result);
      toast.success("Retention saved.");
    },
  });

  const fields: [string, string, string, (v: string) => void, number][] = [
    [
      "retention-conversations",
      "Conversations (days)",
      conversations,
      setConversations,
      1,
    ],
    [
      "retention-chat-files",
      "Files attached in chat (days)",
      chatFiles,
      setChatFiles,
      1,
    ],
    ["retention-audit", "Audit entries (days)", auditDays, setAuditDays, 30],
  ];

  return (
    <form
      className="flex flex-col gap-5"
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <div className="grid gap-5 md:grid-cols-3">
        {fields.map(([id, label, value, setValue, min]) => (
          <div key={id} className="flex flex-col gap-1.5">
            <Label htmlFor={id}>{label}</Label>
            <Input
              id={id}
              type="number"
              min={min}
              max={3650}
              value={value}
              onChange={(event) => setValue(event.target.value)}
            />
          </div>
        ))}
      </div>
      <p className="text-small text-muted">
        Chat files are deleted this many days after their conversation's last
        message. Deleting old conversations and audit entries starts with a
        later update; the periods saved here will be used then.
      </p>
      {save.isError && (
        <p role="alert" className="text-danger-text">
          Retention could not be saved: {save.error.message}
        </p>
      )}
      <Button type="submit" className="self-start" loading={save.isPending}>
        Save retention
      </Button>
    </form>
  );
}

// --- Memory policy (task 9.1) ----------------------------------------------------------

const MAX_POLICY_CHARACTERS = 2000; // as the server checks it

function MemoryPolicyForm({ saved }: { saved: MemoryPolicy }) {
  const queryClient = useQueryClient();
  const [text, setText] = useState(saved.text);
  const changed = text.trim() !== saved.text;
  const save = useMutation({
    mutationFn: () =>
      call(
        api.PUT("/api/admin/settings/memory-policy", {
          body: { text: text.trim() },
        }),
      ),
    onSuccess: (result) => {
      queryClient.setQueryData(memoryPolicyQuery.queryKey, result);
      toast.success(
        result.version === saved.version
          ? "Memory policy saved."
          : `Memory policy saved as version ${result.version}. People are asked again.`,
      );
    },
  });

  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(event: FormEvent) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="memory-policy-text">Text on the consent card</Label>
        <Textarea
          id="memory-policy-text"
          value={text}
          rows={6}
          maxLength={MAX_POLICY_CHARACTERS}
          aria-describedby="memory-policy-help"
          onChange={(event) => setText(event.target.value)}
        />
        <p id="memory-policy-help" className="text-small text-muted">
          Version {saved.version}. Saving a changed text makes a new version:
          everyone sees the card again, and their earlier choices no longer
          count until they answer.
        </p>
      </div>
      {save.isError && (
        <p role="alert" className="text-danger-text">
          The memory policy could not be saved: {save.error.message}
        </p>
      )}
      <Button
        type="submit"
        className="self-start"
        loading={save.isPending}
        disabled={!changed || !text.trim()}
      >
        Save memory policy
      </Button>
    </form>
  );
}
