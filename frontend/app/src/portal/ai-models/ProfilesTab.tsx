// Profiles: which models answer (chat, fallbacks, helper, vision), the Test button and
// the default profile. Chat reads the default for every answer, so a switch applies to
// the next message.
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  EmptyState,
  Input,
  Label,
  Skeleton,
  StatusChip,
  Textarea,
  api,
  call,
  toast,
} from "@lumen/shared";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";

import {
  type ModelProfile,
  type ModelProvider,
  modelProfilesQuery,
  modelProvidersQuery,
} from "../queries";
import { ConfirmDelete } from "./ConfirmDelete";

const SELECT =
  "min-h-10 rounded-control border border-border bg-surface px-3 py-2 text-text";

function useRefresh() {
  const queryClient = useQueryClient();
  return () => void queryClient.invalidateQueries({ queryKey: ["models"] });
}

export function ProfilesTab({ onAddProvider }: { onAddProvider: () => void }) {
  const profiles = useQuery(modelProfilesQuery);
  const providers = useQuery(modelProvidersQuery);
  const [editing, setEditing] = useState<ModelProfile | "new" | null>(null);
  const noProviders = providers.isSuccess && providers.data.length === 0;

  return (
    <div className="flex flex-col gap-6 pt-4">
      <div>
        <Button onClick={() => setEditing("new")} disabled={noProviders}>
          Add profile
        </Button>
      </div>
      {profiles.isPending ? (
        <Skeleton className="h-32" />
      ) : profiles.isError ? (
        <p role="alert" className="text-danger-text">
          The profiles could not be loaded: {profiles.error.message}
        </p>
      ) : profiles.data.length === 0 ? (
        <EmptyState
          title="No profiles yet"
          description={
            noProviders
              ? "First add a provider: where your AI models run. Then add a profile that says which models answer questions."
              : "Add a profile that says which models answer questions. The first profile becomes the default."
          }
          action={
            noProviders ? (
              <Button variant="secondary" onClick={onAddProvider}>
                Add a provider
              </Button>
            ) : undefined
          }
        />
      ) : (
        <ul aria-label="Profiles" className="flex flex-col gap-4">
          {profiles.data.map((profile) => (
            <ProfileCard
              key={profile.id}
              profile={profile}
              onEdit={() => setEditing(profile)}
            />
          ))}
        </ul>
      )}
      <Dialog
        open={editing !== null}
        onOpenChange={(open) => !open && setEditing(null)}
      >
        {editing !== null && (
          <ProfileDialog
            profile={editing === "new" ? null : editing}
            providers={providers.data ?? []}
            onDone={() => setEditing(null)}
          />
        )}
      </Dialog>
    </div>
  );
}

function Capability({ name, value }: { name: string; value: unknown }) {
  return (
    <StatusChip tone={value ? "success" : "neutral"}>
      {name}: {value ? "yes" : "no"}
    </StatusChip>
  );
}

function ProfileCard({
  profile,
  onEdit,
}: {
  profile: ModelProfile;
  onEdit: () => void;
}) {
  const refresh = useRefresh();
  const caps = profile.capabilities;
  const tested = typeof caps.tested_at === "string" ? caps.tested_at : null;
  const errors =
    caps.errors && typeof caps.errors === "object"
      ? Object.entries(caps.errors as Record<string, string>)
      : [];

  const test = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/admin/models/profiles/{profile_id}/test", {
          params: { path: { profile_id: profile.id } },
        }),
      ),
    onSuccess: (result) => {
      toast.success(
        result.capabilities.chat
          ? `${profile.name}: the chat model answered.`
          : `${profile.name}: the chat model didn't answer.`,
      );
      refresh();
    },
    onError: (error) => toast.error(error.message),
  });
  const makeDefault = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/admin/models/profiles/{profile_id}/default", {
          params: { path: { profile_id: profile.id } },
        }),
      ),
    onSuccess: () => {
      toast.success(`${profile.name} is now the default profile.`);
      refresh();
    },
    onError: (error) => toast.error(error.message),
  });
  const remove = useMutation({
    mutationFn: () =>
      call(
        api.DELETE("/api/admin/models/profiles/{profile_id}", {
          params: { path: { profile_id: profile.id } },
        }),
      ),
    onSuccess: () => {
      toast.success(`Profile ${profile.name} deleted.`);
      refresh();
    },
    onError: (error) => toast.error(error.message),
  });

  return (
    <li
      aria-label={profile.name}
      className="flex flex-col gap-3 rounded-card border border-border bg-surface-raised p-5"
    >
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-heading font-semibold">{profile.name}</h2>
        {profile.is_default && <Badge variant="accent">Default</Badge>}
      </div>
      <dl className="grid gap-x-6 gap-y-1 text-small md:grid-cols-[max-content_1fr]">
        <dt className="text-muted">Chat model</dt>
        <dd>
          <code>{profile.chat_model}</code>
        </dd>
        <dt className="text-muted">Fallbacks</dt>
        <dd>
          {profile.fallback_models.length > 0
            ? profile.fallback_models.map((m) => (
                <code key={m} className="mr-2">
                  {m}
                </code>
              ))
            : "None"}
        </dd>
        <dt className="text-muted">Helper model</dt>
        <dd>
          <code>{profile.helper_model}</code>
        </dd>
        <dt className="text-muted">Vision model</dt>
        <dd>
          {profile.vision_model ? (
            <code>{profile.vision_model}</code>
          ) : (
            "The chat model"
          )}
        </dd>
        <dt className="text-muted">Temperature · answer length</dt>
        <dd>
          {profile.temperature} · up to{" "}
          {profile.max_answer_tokens.toLocaleString()} tokens
        </dd>
      </dl>
      <div className="flex flex-wrap items-center gap-2">
        {tested ? (
          <>
            <Capability name="Chat" value={caps.chat} />
            <Capability name="Tools" value={caps.tools} />
            <Capability name="Images" value={caps.vision} />
            <span className="text-small text-muted">
              Tested {new Date(tested).toLocaleString()}
            </span>
          </>
        ) : (
          <span className="text-small text-muted">
            Not tested yet. Test it so chat knows whether the model can use
            tools and read images.
          </span>
        )}
      </div>
      {errors.length > 0 && (
        <ul className="text-small text-danger-text">
          {errors.map(([step, error]) => (
            <li key={step}>
              {step}: {error}
            </li>
          ))}
        </ul>
      )}
      <div className="flex flex-wrap gap-2">
        <Button
          variant="secondary"
          size="sm"
          loading={test.isPending}
          onClick={() => test.mutate()}
        >
          Test
        </Button>
        {!profile.is_default && (
          <Button
            variant="secondary"
            size="sm"
            loading={makeDefault.isPending}
            onClick={() => makeDefault.mutate()}
          >
            Make default
          </Button>
        )}
        <Button variant="secondary" size="sm" onClick={onEdit}>
          Edit
        </Button>
        <ConfirmDelete
          title={`Delete ${profile.name}?`}
          description="Chat stops using this profile. This can't be undone."
          disabledReason={
            profile.is_default
              ? "This is the default profile. Make another profile the default first."
              : undefined
          }
          pending={remove.isPending}
          onConfirm={(close) => remove.mutate(undefined, { onSuccess: close })}
        />
      </div>
    </li>
  );
}

/** "Provider:model" split into its two parts (provider names have no ":"). */
function split(ref: string | null | undefined): [string, string] {
  if (!ref) return ["", ""];
  const at = ref.indexOf(":");
  return at < 0 ? ["", ref] : [ref.slice(0, at), ref.slice(at + 1)];
}

function ModelPicker({
  id,
  label,
  help,
  value,
  providers,
  onChange,
  optional = false,
}: {
  id: string;
  label: string;
  help?: string;
  value: string;
  providers: ModelProvider[];
  onChange: (value: string) => void;
  optional?: boolean;
}) {
  const [provider, model] = split(value);
  const join = (p: string, m: string) => (p || m ? `${p}:${m}` : "");
  return (
    <fieldset className="flex flex-col gap-1.5">
      <legend className="mb-1.5 font-medium">{label}</legend>
      <div className="grid gap-2 md:grid-cols-[minmax(10rem,1fr)_2fr]">
        <div className="flex flex-col gap-1">
          <Label htmlFor={`${id}-provider`} className="text-small">
            Provider
          </Label>
          <select
            id={`${id}-provider`}
            className={SELECT}
            value={provider}
            onChange={(event) => onChange(join(event.target.value, model))}
          >
            <option value="">{optional ? "None" : "Choose…"}</option>
            {providers.map((p) => (
              <option key={p.id} value={p.name}>
                {p.name}
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor={`${id}-model`} className="text-small">
            Model
          </Label>
          <Input
            id={`${id}-model`}
            value={model}
            placeholder="azure/gpt-4o"
            aria-describedby={help ? `${id}-help` : undefined}
            onChange={(event) => onChange(join(provider, event.target.value))}
          />
        </div>
      </div>
      {help && (
        <p id={`${id}-help`} className="text-small text-muted">
          {help}
        </p>
      )}
    </fieldset>
  );
}

function ProfileDialog({
  profile,
  providers,
  onDone,
}: {
  profile: ModelProfile | null;
  providers: ModelProvider[];
  onDone: () => void;
}) {
  const refresh = useRefresh();
  const [name, setName] = useState(profile?.name ?? "");
  const [chat, setChat] = useState(profile?.chat_model ?? "");
  const [helper, setHelper] = useState(profile?.helper_model ?? "");
  const [vision, setVision] = useState(profile?.vision_model ?? "");
  const [fallbacks, setFallbacks] = useState(
    (profile?.fallback_models ?? []).join("\n"),
  );
  const [temperature, setTemperature] = useState(
    String(profile?.temperature ?? 0.2),
  );
  const [maxTokens, setMaxTokens] = useState(
    String(profile?.max_answer_tokens ?? 1200),
  );

  const save = useMutation({
    mutationFn: () => {
      const body = {
        name: name.trim(),
        chat_model: chat,
        helper_model: helper,
        vision_model: vision.replace(/^:$/, "") || null,
        fallback_models: fallbacks
          .split("\n")
          .map((line) => line.trim())
          .filter(Boolean),
        temperature: Number(temperature),
        max_answer_tokens: Number(maxTokens),
      };
      return profile
        ? call(
            api.PUT("/api/admin/models/profiles/{profile_id}", {
              params: { path: { profile_id: profile.id } },
              body,
            }),
          )
        : call(api.POST("/api/admin/models/profiles", { body }));
    },
    onSuccess: (saved) => {
      toast.success(`Profile ${saved.name} saved. Test it to check it works.`);
      refresh();
      onDone();
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    save.mutate();
  }

  return (
    <DialogContent className="max-h-[90vh] overflow-y-auto">
      <form onSubmit={submit} className="flex flex-col gap-4">
        <DialogHeader>
          <DialogTitle>
            {profile ? `Edit ${profile.name}` : "Add a profile"}
          </DialogTitle>
          <DialogDescription>
            Models use LiteLLM names, for example azure/gpt-4o,
            bedrock/anthropic.claude-3-5-sonnet or ollama_chat/qwen3:4b.
          </DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="profile-name">Name</Label>
          <Input
            id="profile-name"
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="Everyday"
          />
        </div>
        <ModelPicker
          id="profile-chat"
          label="Chat model"
          help="Writes the answers."
          value={chat}
          providers={providers}
          onChange={setChat}
        />
        <ModelPicker
          id="profile-helper"
          label="Helper model"
          help="Small, cheap and fast: understands questions and writes titles."
          value={helper}
          providers={providers}
          onChange={setHelper}
        />
        <ModelPicker
          id="profile-vision"
          label="Vision model (optional)"
          help="Reads images in chat. Leave empty to use the chat model."
          value={vision}
          providers={providers}
          onChange={setVision}
          optional
        />
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="profile-fallbacks">Fallback models</Label>
          <Textarea
            id="profile-fallbacks"
            value={fallbacks}
            onChange={(event) => setFallbacks(event.target.value)}
            placeholder="Azure backup:azure/gpt-4o-mini"
            aria-describedby="profile-fallbacks-help"
          />
          <p id="profile-fallbacks-help" className="text-small text-muted">
            One per line, as provider name:model. Tried in order when the chat
            model times out or is busy. At most 5.
          </p>
        </div>
        <div className="grid gap-4 md:grid-cols-2">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="profile-temperature">Temperature</Label>
            <Input
              id="profile-temperature"
              type="number"
              min={0}
              max={2}
              step={0.1}
              value={temperature}
              onChange={(event) => setTemperature(event.target.value)}
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="profile-max-tokens">Longest answer (tokens)</Label>
            <Input
              id="profile-max-tokens"
              type="number"
              min={64}
              max={32000}
              value={maxTokens}
              onChange={(event) => setMaxTokens(event.target.value)}
            />
          </div>
        </div>
        {save.isError && (
          <p role="alert" className="text-danger-text">
            The profile could not be saved: {save.error.message}
          </p>
        )}
        <DialogFooter>
          <Button type="button" variant="secondary" onClick={onDone}>
            Cancel
          </Button>
          <Button
            type="submit"
            disabled={!name.trim() || !chat || !helper}
            loading={save.isPending}
          >
            Save profile
          </Button>
        </DialogFooter>
      </form>
    </DialogContent>
  );
}
