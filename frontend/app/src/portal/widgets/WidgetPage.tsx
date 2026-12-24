// One widget's settings (task 7.3, DESIGN §17.3 Widget, §16): allowed sites, sign-in
// (anonymous visitors, creating people), look with a live preview, greeting and
// suggested questions, handover, AI model profile, embed code and signing secret.
import {
  Button,
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  EmptyState,
  Input,
  Label,
  PageHeader,
  Skeleton,
  Switch,
  Textarea,
  api,
  call,
  isAccentColor,
  toast,
} from "@lumen/shared";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "@tanstack/react-router";
import { Copy } from "lucide-react";
import { type FormEvent, type ReactNode, useState } from "react";

import { assistantQuery } from "../../chat/queries";
import { ConfirmDelete } from "../ai-models/ConfirmDelete";
import {
  type AssistantSettings,
  type Widget,
  assistantSettingsQuery,
  modelProfilesQuery,
  widgetQuery,
} from "../queries";
import { type EmbedMode, type EmbedPosition, embedCode } from "./embed";
import { SecretShown } from "./SecretShown";
import { WidgetPreview } from "./WidgetPreview";
import { siteLines } from "./WidgetsPage";

const SELECT =
  "min-h-10 rounded-control border border-border bg-surface px-3 py-2 text-text";
// Lumen's own accent (tokens.css), shown in the colour picker when none is set.
const DEFAULT_ACCENT = "#0f766e";
// As the server checks them.
const MAX_SUGGESTED_QUESTIONS = 4;
const MAX_QUESTION_CHARACTERS = 150;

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

export function WidgetPage() {
  const { widgetId } = useParams({ from: "/portal/widget/$widgetId" });
  const widget = useQuery(widgetQuery(widgetId));
  const assistant = useQuery(assistantSettingsQuery);

  if (widget.isPending || assistant.isPending)
    return <Skeleton className="mx-auto h-40 max-w-5xl" />;
  if (!widget.data)
    return (
      <EmptyState
        title="Widget not found"
        description="It may have been deleted."
        action={
          <Button asChild variant="secondary">
            <Link to="/portal/widget">Back to widgets</Link>
          </Button>
        }
      />
    );
  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-6">
      <PageHeader
        title={widget.data.name}
        description={`Widget · ${widget.data.allowed_origins.join(", ")}`}
        actions={<DeleteWidget widget={widget.data} />}
      />
      {/* Remount when the saved widget changes, so the form starts from it. */}
      <SettingsForm
        key={JSON.stringify(widget.data)}
        saved={widget.data}
        assistant={assistant.data}
      />
      <EmbedCode widget={widget.data} />
      <SigningSecret widget={widget.data} />
    </div>
  );
}

// --- Settings with the live preview ------------------------------------------------------

function SettingsForm({
  saved,
  assistant,
}: {
  saved: Widget;
  assistant: AssistantSettings | undefined;
}) {
  const queryClient = useQueryClient();
  const profiles = useQuery(modelProfilesQuery);
  const [name, setName] = useState(saved.name);
  const [sites, setSites] = useState(saved.allowed_origins.join("\n"));
  const [anonymous, setAnonymous] = useState(saved.allow_anonymous);
  const [createUsers, setCreateUsers] = useState(saved.auto_create_users);
  const [accent, setAccent] = useState(saved.appearance.accent_color ?? "");
  const [title, setTitle] = useState(saved.appearance.title ?? "");
  const [greeting, setGreeting] = useState(saved.greeting ?? "");
  const [suggestions, setSuggestions] = useState(
    saved.suggested_questions.join("\n"),
  );
  const [handover, setHandover] = useState(saved.handover_enabled);
  const [profile, setProfile] = useState(saved.model_profile_id ?? "");
  const [adminDesignations, setAdminDesignations] = useState(
    saved.admin_designations.join("\n"),
  );

  const questions = siteLines(suggestions);
  const tooManyQuestions =
    questions.length > MAX_SUGGESTED_QUESTIONS ||
    questions.some((question) => question.length > MAX_QUESTION_CHARACTERS);
  const accentValid = accent === "" || isAccentColor(accent);
  const assistantName = assistant?.assistant_name ?? "Assistant";
  const fill = (text: string) =>
    text
      .replaceAll("{assistant_name}", assistantName)
      .replaceAll("{company_name}", assistant?.company_name ?? "");

  const save = useMutation({
    mutationFn: () =>
      call(
        api.PATCH("/api/admin/widgets/{widget_id}", {
          params: { path: { widget_id: saved.id } },
          body: {
            name: name.trim(),
            allowed_origins: siteLines(sites),
            allow_anonymous: anonymous,
            auto_create_users: createUsers,
            appearance: {
              accent_color: accent ? accent.toLowerCase() : null,
              title: title.trim() || null,
            },
            greeting: greeting.trim() || null,
            suggested_questions: questions,
            handover_enabled: handover,
            model_profile_id: profile || null,
            admin_designations: siteLines(adminDesignations),
          },
        }),
      ),
    onSuccess: (result) => {
      queryClient.setQueryData(widgetQuery(saved.id).queryKey, result);
      void queryClient.invalidateQueries({ queryKey: ["widgets"] });
      toast.success("Widget saved. Host pages show it when they next load.");
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    save.mutate();
  }

  return (
    <form
      className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_22rem]"
      onSubmit={submit}
      aria-label="Widget settings"
    >
      <div className="flex flex-col gap-6">
        <Section
          id="widget-sites-heading"
          title="Sites and sign-in"
          description="Where the chat may appear, and who may use it."
        >
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="widget-name">Name</Label>
            <Input
              id="widget-name"
              value={name}
              maxLength={100}
              onChange={(event) => setName(event.target.value)}
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="widget-sites">Allowed sites</Label>
            <Textarea
              id="widget-sites"
              value={sites}
              aria-describedby="widget-sites-help"
              onChange={(event) => setSites(event.target.value)}
            />
            <p id="widget-sites-help" className="text-small text-muted">
              One site address per line, like https://intranet.example.com. On
              any other site the widget refuses to sign in.
            </p>
          </div>
          <div className="flex items-start gap-3">
            <Switch
              id="widget-anonymous"
              checked={anonymous}
              onCheckedChange={setAnonymous}
              aria-describedby="widget-anonymous-help"
            />
            <div className="flex flex-col gap-0.5">
              <Label htmlFor="widget-anonymous">
                Anyone can chat without signing in
              </Label>
              <p id="widget-anonymous-help" className="text-small text-muted">
                Visitors see only documents marked public.
              </p>
            </div>
          </div>
          <div className="flex items-start gap-3">
            <Switch
              id="widget-create-users"
              checked={createUsers}
              onCheckedChange={setCreateUsers}
              aria-describedby="widget-create-users-help"
            />
            <div className="flex flex-col gap-0.5">
              <Label htmlFor="widget-create-users">
                Add people the host app signs in who aren't in Lumen yet
              </Label>
              <p
                id="widget-create-users-help"
                className="text-small text-muted"
              >
                They start without roles. Roles never come from the host app.
              </p>
            </div>
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="widget-admin-designations">
              Designations that make someone an admin (optional)
            </Label>
            <Textarea
              id="widget-admin-designations"
              value={adminDesignations}
              placeholder={"Director\nHR\nManager"}
              aria-describedby="widget-admin-designations-help"
              onChange={(event) => setAdminDesignations(event.target.value)}
            />
            <p
              id="widget-admin-designations-help"
              className="text-small text-muted"
            >
              One per line, exactly as the host app sends it (capitals don't
              matter). At each sign-in, a listed designation makes the person an
              admin, and another one takes that admin away again. Admins you
              made by hand never change. Leave empty to turn this off.
            </p>
          </div>
        </Section>

        <Section
          id="widget-look-heading"
          title="Look"
          description="One accent colour for buttons and links, and the chat window's title."
        >
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="widget-accent">Accent colour</Label>
            <div className="flex flex-wrap items-center gap-2">
              <input
                type="color"
                aria-label="Pick the accent colour"
                value={isAccentColor(accent) ? accent : DEFAULT_ACCENT}
                onChange={(event) => setAccent(event.target.value)}
                className="h-10 w-14 cursor-pointer rounded-control border border-border-control bg-surface-raised p-1"
              />
              <Input
                id="widget-accent"
                value={accent}
                placeholder={`${DEFAULT_ACCENT} (Lumen's teal)`}
                maxLength={7}
                className="w-48 font-mono"
                aria-invalid={!accentValid || undefined}
                aria-describedby="widget-accent-help"
                onChange={(event) => setAccent(event.target.value.trim())}
              />
              {accent && (
                <Button
                  type="button"
                  variant="ghost"
                  onClick={() => setAccent("")}
                >
                  Use Lumen's teal
                </Button>
              )}
            </div>
            <p
              id="widget-accent-help"
              className={
                accentValid
                  ? "text-small text-muted"
                  : "text-small text-danger-text"
              }
            >
              A colour like #b91c1c. Text on it turns white or black, whichever
              is easier to read.
            </p>
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="widget-title">Window title (optional)</Label>
            <Input
              id="widget-title"
              value={title}
              maxLength={60}
              placeholder={assistantName}
              onChange={(event) => setTitle(event.target.value)}
            />
          </div>
        </Section>

        <Section
          id="widget-greeting-heading"
          title="Greeting and suggested questions"
          description="What people see before they ask anything. Leave empty to use the ones from Settings."
        >
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="widget-greeting">Greeting (optional)</Label>
            <Textarea
              id="widget-greeting"
              value={greeting}
              maxLength={500}
              placeholder={assistant?.greeting}
              aria-describedby="widget-greeting-help"
              onChange={(event) => setGreeting(event.target.value)}
            />
            <p id="widget-greeting-help" className="text-small text-muted">
              {"{assistant_name}"} and {"{company_name}"} are filled in.
            </p>
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="widget-suggestions">
              Suggested questions (optional)
            </Label>
            <Textarea
              id="widget-suggestions"
              value={suggestions}
              placeholder={(assistant?.suggested_questions ?? []).join("\n")}
              aria-describedby="widget-suggestions-help"
              aria-invalid={tooManyQuestions || undefined}
              onChange={(event) => setSuggestions(event.target.value)}
            />
            <p
              id="widget-suggestions-help"
              className={
                tooManyQuestions
                  ? "text-small text-danger-text"
                  : "text-small text-muted"
              }
            >
              One question per line, up to {MAX_SUGGESTED_QUESTIONS}, each at
              most {MAX_QUESTION_CHARACTERS} characters.
            </p>
          </div>
        </Section>

        <Section
          id="widget-handover-heading"
          title="Handover"
          description="Agents, business hours and wait times are set on the Handover page."
        >
          <div className="flex items-center gap-3">
            <Switch
              id="widget-handover"
              checked={handover}
              onCheckedChange={setHandover}
            />
            <Label htmlFor="widget-handover">
              Let people ask for a person in this widget
            </Label>
          </div>
        </Section>

        <Section
          id="widget-model-heading"
          title="AI model"
          description="The model profile that answers in this widget."
        >
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="widget-profile">Model profile</Label>
            <select
              id="widget-profile"
              className={SELECT}
              value={profile}
              onChange={(event) => setProfile(event.target.value)}
            >
              <option value="">The default profile</option>
              {(profiles.data ?? []).map((option) => (
                <option key={option.id} value={option.id}>
                  {option.name}
                </option>
              ))}
            </select>
          </div>
        </Section>

        {save.isError && (
          <p role="alert" className="text-danger-text">
            The widget could not be saved: {save.error.message}
          </p>
        )}
        <Button
          type="submit"
          className="self-start"
          disabled={
            !name.trim() ||
            siteLines(sites).length === 0 ||
            !accentValid ||
            tooManyQuestions
          }
          loading={save.isPending}
        >
          Save widget
        </Button>
      </div>
      <WidgetPreview
        className="lg:sticky lg:top-6"
        settings={{
          accentColor: accentValid && accent ? accent : null,
          title: title.trim() || assistantName,
          greeting: fill(greeting.trim() || assistant?.greeting || ""),
          questions: questions.length
            ? questions
            : (assistant?.suggested_questions ?? []),
          handover,
        }}
      />
    </form>
  );
}

// --- Embed code -------------------------------------------------------------------------

function EmbedCode({ widget }: { widget: Widget }) {
  const [mode, setMode] = useState<EmbedMode>("bubble");
  const [position, setPosition] = useState<EmbedPosition>("bottom-right");
  const [tokenUrl, setTokenUrl] = useState(
    widget.allow_anonymous ? "" : "/api/lumen-token",
  );
  // Lumen's public address (`server.public_url`), which may differ from the address
  // this admin uses (a portal's `https://portal.example.com/chatbot`).
  const assistant = useQuery(assistantQuery);
  const code = embedCode({
    lumenUrl: assistant.data?.public_url ?? window.location.origin,
    widgetId: widget.id,
    tokenUrl,
    mode,
    position,
  });

  async function copy() {
    try {
      await navigator.clipboard.writeText(code);
      toast.success("Embed code copied.");
    } catch {
      toast.error("Copying didn't work. Select the code and copy it.");
    }
  }

  return (
    <Section
      id="widget-embed-heading"
      title="Embed code"
      description="Paste this into the host app's pages. Its server must sign each user's token with the signing secret (see docs/widget/README.md)."
    >
      <div className="grid gap-5 md:grid-cols-3">
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="embed-mode">Shown as</Label>
          <select
            id="embed-mode"
            className={SELECT}
            value={mode}
            onChange={(event) => setMode(event.target.value as EmbedMode)}
          >
            <option value="bubble">A chat bubble in a corner</option>
            <option value="panel">A panel docked to the side</option>
            <option value="inline">Part of the page</option>
          </select>
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="embed-position">Corner</Label>
          <select
            id="embed-position"
            className={SELECT}
            value={position}
            disabled={mode === "inline"}
            onChange={(event) =>
              setPosition(event.target.value as EmbedPosition)
            }
          >
            <option value="bottom-right">Bottom right</option>
            <option value="bottom-left">Bottom left</option>
            <option value="top-right">Top right</option>
            <option value="top-left">Top left</option>
          </select>
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="embed-token-url">Host app's token address</Label>
          <Input
            id="embed-token-url"
            value={tokenUrl}
            placeholder={
              widget.allow_anonymous ? "Empty: visitors chat anonymously" : ""
            }
            onChange={(event) => setTokenUrl(event.target.value)}
          />
        </div>
      </div>
      <pre
        aria-label="Embed code"
        className="overflow-x-auto rounded-control border border-border bg-surface-sunken p-4 font-mono text-small"
      >
        {code}
      </pre>
      <Button
        type="button"
        variant="secondary"
        className="self-start"
        onClick={() => void copy()}
      >
        <Copy aria-hidden="true" />
        Copy embed code
      </Button>
    </Section>
  );
}

// --- Signing secret ---------------------------------------------------------------------

function SigningSecret({ widget }: { widget: Widget }) {
  const [open, setOpen] = useState(false);
  const rotate = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/admin/widgets/{widget_id}/secret", {
          params: { path: { widget_id: widget.id } },
        }),
      ),
  });

  function change(next: boolean) {
    setOpen(next);
    if (!next) rotate.reset();
  }

  return (
    <Section
      id="widget-secret-heading"
      title="Signing secret"
      description="The host app's server signs its users' sign-in tokens with it. Lumen showed it once, when the widget was added."
    >
      <Dialog open={open} onOpenChange={change}>
        <Button
          type="button"
          variant="secondary"
          className="self-start"
          onClick={() => setOpen(true)}
        >
          Make a new signing secret
        </Button>
        <DialogContent>
          {rotate.data ? (
            <>
              <DialogHeader>
                <DialogTitle>New signing secret</DialogTitle>
                <DialogDescription>
                  The old secret no longer works. Put this one on the host app's
                  server now.
                </DialogDescription>
              </DialogHeader>
              <SecretShown secret={rotate.data.signing_secret} />
              <DialogFooter>
                <DialogClose asChild>
                  <Button>I've stored it</Button>
                </DialogClose>
              </DialogFooter>
            </>
          ) : (
            <>
              <DialogHeader>
                <DialogTitle>Make a new signing secret?</DialogTitle>
                <DialogDescription>
                  Sign-in tokens signed with the current secret stop working at
                  once, until the host app's server uses the new one. People
                  already chatting keep their session until it ends.
                </DialogDescription>
              </DialogHeader>
              {rotate.isError && (
                <p role="alert" className="text-danger-text">
                  {rotate.error.message}
                </p>
              )}
              <DialogFooter>
                <DialogClose asChild>
                  <Button variant="secondary">Cancel</Button>
                </DialogClose>
                <Button
                  variant="danger"
                  loading={rotate.isPending}
                  onClick={() => rotate.mutate()}
                >
                  Make a new secret
                </Button>
              </DialogFooter>
            </>
          )}
        </DialogContent>
      </Dialog>
    </Section>
  );
}

// --- Delete -----------------------------------------------------------------------------

function DeleteWidget({ widget }: { widget: Widget }) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const remove = useMutation({
    mutationFn: () =>
      call(
        api.DELETE("/api/admin/widgets/{widget_id}", {
          params: { path: { widget_id: widget.id } },
        }),
      ),
    onSuccess: () => {
      queryClient.removeQueries({ queryKey: ["widgets", widget.id] });
      void queryClient.invalidateQueries({ queryKey: ["widgets"] });
      toast.success(`Widget ${widget.name} deleted.`);
      void navigate({ to: "/portal/widget" });
    },
  });
  return (
    <ConfirmDelete
      title={`Delete the widget ${widget.name}?`}
      description="Host pages that use it stop showing the chat, and everyone chatting in it is signed out. Their conversations are kept."
      pending={remove.isPending}
      onConfirm={() => remove.mutate()}
    />
  );
}
