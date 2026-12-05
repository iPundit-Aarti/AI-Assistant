// Providers: where models run (Azure OpenAI, Bedrock, OpenAI, Anthropic, Vertex, any
// OpenAI-compatible server, or Ollama). Credentials are stored encrypted and never shown
// again; leaving them blank when editing keeps the saved ones.
import {
  Badge,
  Button,
  Checkbox,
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
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Textarea,
  api,
  call,
  toast,
} from "@lumen/shared";
import type { Schema } from "@lumen/shared";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";

import { type ModelProvider, modelProvidersQuery } from "../queries";
import { ConfirmDelete } from "./ConfirmDelete";
import { OllamaPanel } from "./OllamaPanel";

type Kind = Schema<"ProviderIn">["kind"];

interface KindInfo {
  label: string;
  config: { key: string; label: string; placeholder?: string }[];
  secrets: { key: string; label: string; multiline?: boolean }[];
}

// What each kind needs (lumen/llm/store.py turns these into LiteLLM arguments).
export const KINDS: Record<Kind, KindInfo> = {
  azure: {
    label: "Azure OpenAI",
    config: [
      {
        key: "endpoint",
        label: "Endpoint",
        placeholder: "https://my-resource.openai.azure.com",
      },
      { key: "api_version", label: "API version", placeholder: "2024-10-21" },
    ],
    secrets: [{ key: "api_key", label: "API key" }],
  },
  bedrock: {
    label: "AWS Bedrock",
    config: [{ key: "region", label: "Region", placeholder: "eu-west-1" }],
    secrets: [
      { key: "aws_access_key_id", label: "Access key ID" },
      { key: "aws_secret_access_key", label: "Secret access key" },
      { key: "aws_session_token", label: "Session token (optional)" },
    ],
  },
  openai: {
    label: "OpenAI",
    config: [],
    secrets: [{ key: "api_key", label: "API key" }],
  },
  anthropic: {
    label: "Anthropic",
    config: [],
    secrets: [{ key: "api_key", label: "API key" }],
  },
  vertex: {
    label: "Google Vertex AI",
    config: [
      { key: "project", label: "Project ID" },
      { key: "region", label: "Region", placeholder: "europe-west4" },
    ],
    secrets: [
      {
        key: "vertex_credentials",
        label: "Service account key (JSON)",
        multiline: true,
      },
    ],
  },
  openai_compatible: {
    label: "OpenAI-compatible server",
    config: [
      {
        key: "endpoint",
        label: "Endpoint",
        placeholder: "https://llm.internal.example.com/v1",
      },
    ],
    secrets: [{ key: "api_key", label: "API key (if the server needs one)" }],
  },
  ollama: {
    label: "Ollama",
    config: [
      {
        key: "endpoint",
        label: "Address",
        placeholder: "http://localhost:11434",
      },
    ],
    secrets: [],
  },
  fake: { label: "Test model (offline)", config: [], secrets: [] },
};

const SELECT =
  "min-h-10 rounded-control border border-border bg-surface px-3 py-2 text-text";

export function kindLabel(kind: string): string {
  return kind in KINDS ? KINDS[kind as Kind].label : kind;
}

export function ProvidersTab() {
  const providers = useQuery(modelProvidersQuery);
  const [editing, setEditing] = useState<ModelProvider | "new" | null>(null);
  const items = providers.data ?? [];
  const ollamaProviders = items.filter((p) => p.kind === "ollama");

  return (
    <div className="flex flex-col gap-6 pt-4">
      <div>
        <Button onClick={() => setEditing("new")}>Add provider</Button>
      </div>
      {providers.isPending ? (
        <Skeleton className="h-32" />
      ) : providers.isError ? (
        <p role="alert" className="text-danger-text">
          The providers could not be loaded: {providers.error.message}
        </p>
      ) : items.length === 0 ? (
        <EmptyState
          title="No providers yet"
          description="Add where your AI models run, for example your company's Azure OpenAI or AWS Bedrock account."
        />
      ) : (
        <Table aria-label="Providers">
          <TableHeader>
            <TableRow>
              <TableHead>Name</TableHead>
              <TableHead>Kind</TableHead>
              <TableHead>Credentials</TableHead>
              <TableHead>Used by</TableHead>
              <TableHead>
                <span className="sr-only">Actions</span>
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {items.map((provider) => (
              <TableRow key={provider.id}>
                <TableCell className="font-medium">{provider.name}</TableCell>
                <TableCell>
                  {kindLabel(provider.kind)}
                  {typeof provider.config.endpoint === "string" && (
                    <div className="text-small text-muted">
                      {provider.config.endpoint}
                    </div>
                  )}
                </TableCell>
                <TableCell>
                  {provider.secret_names.length > 0 ? (
                    <Badge>Saved</Badge>
                  ) : (
                    <span className="text-muted">None</span>
                  )}
                </TableCell>
                <TableCell>{provider.used_by.join(", ") || "None"}</TableCell>
                <TableCell className="text-right">
                  <div className="flex justify-end gap-2">
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => setEditing(provider)}
                    >
                      Edit
                    </Button>
                    <DeleteProvider provider={provider} />
                  </div>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      {ollamaProviders.length > 0 ? (
        ollamaProviders.map((p) => <OllamaPanel key={p.id} provider={p} />)
      ) : (
        <OllamaPanel provider={null} />
      )}
      <Dialog
        open={editing !== null}
        onOpenChange={(open) => !open && setEditing(null)}
      >
        {editing !== null && (
          <ProviderDialog
            provider={editing === "new" ? null : editing}
            onDone={() => setEditing(null)}
          />
        )}
      </Dialog>
    </div>
  );
}

function DeleteProvider({ provider }: { provider: ModelProvider }) {
  const queryClient = useQueryClient();
  const remove = useMutation({
    mutationFn: () =>
      call(
        api.DELETE("/api/admin/models/providers/{provider_id}", {
          params: { path: { provider_id: provider.id } },
        }),
      ),
    onSuccess: () => {
      toast.success(`Provider ${provider.name} deleted.`);
      void queryClient.invalidateQueries({ queryKey: ["models"] });
    },
    onError: (error) => toast.error(error.message),
  });
  return (
    <ConfirmDelete
      title={`Delete ${provider.name}?`}
      description="Its saved credentials are deleted too. This can't be undone."
      disabledReason={
        provider.used_by.length > 0
          ? "Profiles use this provider. Change them first."
          : undefined
      }
      pending={remove.isPending}
      onConfirm={(close) => remove.mutate(undefined, { onSuccess: close })}
    />
  );
}

function ProviderDialog({
  provider,
  onDone,
}: {
  provider: ModelProvider | null;
  onDone: () => void;
}) {
  const queryClient = useQueryClient();
  const [kind, setKind] = useState<Kind>(
    provider && provider.kind in KINDS ? (provider.kind as Kind) : "azure",
  );
  const [name, setName] = useState(provider?.name ?? "");
  const [config, setConfig] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      Object.entries(provider?.config ?? {}).map(([k, v]) => [k, String(v)]),
    ),
  );
  const [secrets, setSecrets] = useState<Record<string, string>>({});
  const [clearSecrets, setClearSecrets] = useState(false);
  const info = KINDS[kind];

  const save = useMutation({
    mutationFn: () => {
      const typed = Object.fromEntries(
        Object.entries(secrets).filter(([, v]) => v.trim()),
      );
      const keptConfig =
        kind === "fake"
          ? (provider?.config ?? {})
          : Object.fromEntries(
              info.config
                .map((field) => [field.key, (config[field.key] ?? "").trim()])
                .filter(([, v]) => v),
            );
      const body = {
        kind,
        name: name.trim(),
        config: keptConfig,
        // Blank fields keep the saved credentials when editing.
        ...(clearSecrets
          ? { secrets: {} }
          : Object.keys(typed).length > 0 || !provider
            ? { secrets: typed }
            : {}),
      };
      return provider
        ? call(
            api.PUT("/api/admin/models/providers/{provider_id}", {
              params: { path: { provider_id: provider.id } },
              body,
            }),
          )
        : call(api.POST("/api/admin/models/providers", { body }));
    },
    onSuccess: (saved) => {
      toast.success(`Provider ${saved.name} saved.`);
      void queryClient.invalidateQueries({ queryKey: ["models"] });
      onDone();
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    if (name.trim()) save.mutate();
  }

  return (
    <DialogContent>
      <form onSubmit={submit} className="flex flex-col gap-4">
        <DialogHeader>
          <DialogTitle>
            {provider ? `Edit ${provider.name}` : "Add a provider"}
          </DialogTitle>
          <DialogDescription>
            Profiles name a model as “provider name:model”, so a renamed
            provider updates its profiles.
          </DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="provider-kind">Kind</Label>
          <select
            id="provider-kind"
            className={SELECT}
            value={kind}
            onChange={(event) => setKind(event.target.value as Kind)}
          >
            {Object.entries(KINDS)
              .filter(([key]) => key !== "fake" || kind === "fake")
              .map(([key, value]) => (
                <option key={key} value={key}>
                  {value.label}
                </option>
              ))}
          </select>
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="provider-name">Name</Label>
          <Input
            id="provider-name"
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="Azure prod"
            aria-describedby="provider-name-help"
          />
          <p id="provider-name-help" className="text-small text-muted">
            Unique, without “:”.
          </p>
        </div>
        {info.config.map((field) => (
          <div key={field.key} className="flex flex-col gap-1.5">
            <Label htmlFor={`provider-${field.key}`}>{field.label}</Label>
            <Input
              id={`provider-${field.key}`}
              value={config[field.key] ?? ""}
              placeholder={field.placeholder}
              onChange={(event) =>
                setConfig({ ...config, [field.key]: event.target.value })
              }
            />
          </div>
        ))}
        {info.secrets.map((field) => (
          <div key={field.key} className="flex flex-col gap-1.5">
            <Label htmlFor={`provider-secret-${field.key}`}>
              {field.label}
            </Label>
            {field.multiline ? (
              <Textarea
                id={`provider-secret-${field.key}`}
                value={secrets[field.key] ?? ""}
                disabled={clearSecrets}
                placeholder={
                  provider?.secret_names.includes(field.key)
                    ? "Saved. Leave blank to keep it."
                    : undefined
                }
                onChange={(event) =>
                  setSecrets({ ...secrets, [field.key]: event.target.value })
                }
              />
            ) : (
              <Input
                id={`provider-secret-${field.key}`}
                type="password"
                autoComplete="off"
                value={secrets[field.key] ?? ""}
                disabled={clearSecrets}
                placeholder={
                  provider?.secret_names.includes(field.key)
                    ? "Saved. Leave blank to keep it."
                    : undefined
                }
                onChange={(event) =>
                  setSecrets({ ...secrets, [field.key]: event.target.value })
                }
              />
            )}
          </div>
        ))}
        {provider && provider.secret_names.length > 0 && (
          <div className="flex items-center gap-2">
            <Checkbox
              id="provider-clear-secrets"
              checked={clearSecrets}
              onCheckedChange={(checked) => setClearSecrets(checked === true)}
            />
            <Label htmlFor="provider-clear-secrets">
              Remove the saved credentials
            </Label>
          </div>
        )}
        {save.isError && (
          <p role="alert" className="text-danger-text">
            The provider could not be saved: {save.error.message}
          </p>
        )}
        <DialogFooter>
          <Button type="button" variant="secondary" onClick={onDone}>
            Cancel
          </Button>
          <Button
            type="submit"
            disabled={!name.trim()}
            loading={save.isPending}
          >
            Save provider
          </Button>
        </DialogFooter>
      </form>
    </DialogContent>
  );
}
