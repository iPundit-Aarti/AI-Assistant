import {
  Button,
  Input,
  Label,
  PageHeader,
  Skeleton,
  api,
  call,
} from "@lumen/shared";
import type { Schema } from "@lumen/shared";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { GeneralSettings } from "./GeneralSettings";
import { OidcSettingsSection } from "./OidcSettings";
import { searchIngestSettingsQuery } from "./queries";

type Settings = Schema<"SettingsOut">;
type Search = Settings["search"];
type Ingest = Settings["ingest"];

const fieldClass =
  "min-h-10 rounded-control border border-border bg-surface px-3 py-2 text-text";

export function SettingsPage() {
  const settings = useQuery(searchIngestSettingsQuery);
  if (settings.isPending) {
    return (
      <div className="mx-auto flex max-w-5xl flex-col gap-6">
        <PageHeader title="Settings" />
        <Skeleton className="h-64" />
      </div>
    );
  }
  if (settings.isError) {
    return (
      <div className="mx-auto flex max-w-5xl flex-col gap-6">
        <PageHeader title="Settings" />
        <p role="alert">Settings could not be loaded. Refresh and try again.</p>
      </div>
    );
  }
  const activeEmbedding = `${settings.data.search.embedder}:${settings.data.search.embedding_model}`;
  return <SettingsForm key={activeEmbedding} settings={settings.data} />;
}

function formSettings(settings: Settings): Settings {
  return settings.pending_embedding
    ? {
        ...settings,
        search: { ...settings.search, ...settings.pending_embedding },
      }
    : settings;
}

function SettingsForm({ settings }: { settings: Settings }) {
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState(() => formSettings(settings));
  const [patternsText, setPatternsText] = useState(
    JSON.stringify(settings.ingest.pii_custom_patterns ?? [], null, 2),
  );
  const [providerKey, setProviderKey] = useState("");
  const [removeProviderKey, setRemoveProviderKey] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [embedderMessage, setEmbedderMessage] = useState("");
  const [rerankerMessage, setRerankerMessage] = useState("");

  const save = useMutation({
    mutationFn: (body: {
      search: Search;
      ingest: Ingest;
      provider_api_key?: string;
    }) => call(api.PUT("/api/admin/settings/search-ingest", { body })),
    onSuccess: async (result) => {
      setDraft(formSettings(result));
      setPatternsText(
        JSON.stringify(result.ingest.pii_custom_patterns ?? [], null, 2),
      );
      setProviderKey("");
      setRemoveProviderKey(false);
      setFormError(null);
      await queryClient.invalidateQueries({
        queryKey: searchIngestSettingsQuery.queryKey,
      });
    },
  });

  const testEmbedder = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/admin/settings/search-ingest/test-embedder", {
          body: {
            embedder: draft?.search.embedder ?? "",
            embedding_model: draft?.search.embedding_model ?? "",
          },
        }),
      ),
    onSuccess: (result) =>
      setEmbedderMessage(
        `Test passed in ${result.elapsed_ms.toLocaleString()} ms; ${result.output_size.toLocaleString()} dimensions.`,
      ),
  });

  const testReranker = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/admin/settings/search-ingest/test-reranker", {
          body: {
            reranker: draft?.search.reranker ?? "",
            reranker_model: draft?.search.reranker_model ?? "",
          },
        }),
      ),
    onSuccess: (result) =>
      setRerankerMessage(
        `Test passed in ${result.elapsed_ms.toLocaleString()} ms; ${result.output_size.toLocaleString()} scores.`,
      ),
  });

  const reembed = useMutation({
    mutationFn: () =>
      call(api.POST("/api/admin/settings/search-ingest/re-embed")),
    onSuccess: async () => {
      await queryClient.invalidateQueries({
        queryKey: searchIngestSettingsQuery.queryKey,
      });
    },
  });

  function updateSearch<K extends keyof Search>(key: K, value: Search[K]) {
    setDraft((current) =>
      current
        ? { ...current, search: { ...current.search, [key]: value } }
        : current,
    );
  }

  function updateIngest<K extends keyof Ingest>(key: K, value: Ingest[K]) {
    setDraft((current) =>
      current
        ? { ...current, ingest: { ...current.ingest, [key]: value } }
        : current,
    );
  }

  function saveSettings(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!draft) return;
    try {
      const patterns = (
        patternsText.trim() ? JSON.parse(patternsText) : []
      ) as Ingest["pii_custom_patterns"];
      setFormError(null);
      save.mutate({
        search: draft.search,
        ingest: { ...draft.ingest, pii_custom_patterns: patterns },
        ...(removeProviderKey
          ? { provider_api_key: "" }
          : providerKey
            ? { provider_api_key: providerKey }
            : {}),
      });
    } catch {
      setFormError("Custom PII patterns must be valid JSON.");
    }
  }

  const embeddingProgress = settings.reembed;
  const embeddingBusy =
    embeddingProgress?.status === "queued" ||
    embeddingProgress?.status === "running";
  const statusMessages = [
    embedderMessage,
    rerankerMessage,
    save.isSuccess ? "Settings saved" : "",
  ].filter(Boolean);

  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-6">
      <PageHeader
        title="Settings"
        description="The assistant, email, retention, search models, document processing and sign-in."
      />
      <GeneralSettings />
      <form className="flex flex-col gap-8" onSubmit={saveSettings}>
        <section className="flex flex-col gap-5 rounded-card border border-border bg-surface-raised p-6">
          <h2 className="text-heading font-semibold">Search models</h2>
          <div className="grid gap-5 md:grid-cols-2">
            <Field label="Embedder" htmlFor="embedder">
              <select
                id="embedder"
                className={fieldClass}
                value={draft.search.embedder}
                onChange={(event) =>
                  updateSearch("embedder", event.target.value)
                }
              >
                {(draft.plugins.embedders ?? []).map((name) => (
                  <option key={name}>{name}</option>
                ))}
              </select>
            </Field>
            <Field label="Embedding model" htmlFor="embedding-model">
              <Input
                id="embedding-model"
                value={draft.search.embedding_model}
                onChange={(event) =>
                  updateSearch("embedding_model", event.target.value)
                }
              />
            </Field>
            <Field label="Reranker" htmlFor="reranker">
              <select
                id="reranker"
                className={fieldClass}
                value={draft.search.reranker}
                onChange={(event) =>
                  updateSearch("reranker", event.target.value)
                }
              >
                {(draft.plugins.rerankers ?? []).map((name) => (
                  <option key={name}>{name}</option>
                ))}
              </select>
            </Field>
            <Field label="Reranker model" htmlFor="reranker-model">
              <Input
                id="reranker-model"
                value={draft.search.reranker_model}
                onChange={(event) =>
                  updateSearch("reranker_model", event.target.value)
                }
              />
            </Field>
          </div>
          <Field label="Query instruction" htmlFor="query-instruction">
            <Input
              id="query-instruction"
              value={draft.search.query_instruction}
              onChange={(event) =>
                updateSearch("query_instruction", event.target.value)
              }
            />
          </Field>
          <div className="flex flex-wrap gap-3">
            <Button
              type="button"
              variant="secondary"
              loading={testEmbedder.isPending}
              onClick={() => {
                setEmbedderMessage("");
                testEmbedder.mutate();
              }}
            >
              Test embedder
            </Button>
            <Button
              type="button"
              variant="secondary"
              loading={testReranker.isPending}
              onClick={() => {
                setRerankerMessage("");
                testReranker.mutate();
              }}
            >
              Test reranker
            </Button>
          </div>
          {statusMessages.length > 0 && (
            <p role="status" className="text-small text-muted">
              {statusMessages.join(" ")}
            </p>
          )}
        </section>

        <section className="flex flex-col gap-5 rounded-card border border-border bg-surface-raised p-6">
          <h2 className="text-heading font-semibold">Ingestion</h2>
          <div className="grid gap-5 md:grid-cols-2">
            <Field label="Chunker" htmlFor="chunker">
              <select
                id="chunker"
                className={fieldClass}
                value={draft.ingest.chunker}
                onChange={(event) =>
                  updateIngest("chunker", event.target.value)
                }
              >
                {(draft.plugins.chunkers ?? []).map((name) => (
                  <option key={name}>{name}</option>
                ))}
              </select>
            </Field>
            <Field label="Personal-data screener" htmlFor="pii-screener">
              <select
                id="pii-screener"
                className={fieldClass}
                value={draft.ingest.pii_screener}
                onChange={(event) =>
                  updateIngest("pii_screener", event.target.value)
                }
              >
                {(draft.plugins.pii_screeners ?? []).map((name) => (
                  <option key={name}>{name}</option>
                ))}
              </select>
            </Field>
            <Field label="Maximum file size (MB)" htmlFor="max-file-mb">
              <Input
                id="max-file-mb"
                type="number"
                min={1}
                value={draft.ingest.max_file_mb}
                onChange={(event) =>
                  updateIngest("max_file_mb", Number(event.target.value))
                }
              />
            </Field>
          </div>
          <Field
            label="Custom PII patterns (JSON array)"
            htmlFor="pii-patterns"
          >
            <textarea
              id="pii-patterns"
              className={`${fieldClass} min-h-32 font-mono text-small`}
              value={patternsText}
              onChange={(event) => setPatternsText(event.target.value)}
              spellCheck={false}
            />
          </Field>
        </section>

        <section className="flex flex-col gap-4 rounded-card border border-border bg-surface-raised p-6">
          <h2 className="text-heading font-semibold">
            Hosted provider credentials
          </h2>
          <p className="text-small text-muted">
            {draft.has_provider_api_key
              ? "A provider key is saved encrypted. Leave this blank to keep it."
              : "Provider keys are encrypted before they are stored."}
          </p>
          <Field label="Provider API key" htmlFor="provider-api-key">
            <Input
              id="provider-api-key"
              type="password"
              autoComplete="new-password"
              value={providerKey}
              onChange={(event) => setProviderKey(event.target.value)}
            />
          </Field>
          {draft.has_provider_api_key && (
            <label className="flex items-center gap-2 text-small">
              <input
                type="checkbox"
                checked={removeProviderKey}
                onChange={(event) => setRemoveProviderKey(event.target.checked)}
              />
              Remove saved provider key
            </label>
          )}
        </section>

        {draft.pending_embedding && (
          <section className="flex flex-col gap-3 rounded-card border border-border bg-surface-raised p-6">
            <h2 className="text-heading font-semibold">Re-embed documents</h2>
            <p>
              {embeddingBusy
                ? "The current model remains active while vectors are rebuilt."
                : `A change to ${draft.pending_embedding.embedding_model} is waiting to be applied.`}
            </p>
            {embeddingBusy && embeddingProgress && (
              <>
                <progress
                  aria-label="Re-embedding progress"
                  className="w-full"
                  max={Math.max(embeddingProgress.total, 1)}
                  value={embeddingProgress.processed}
                />
                <p className="text-small text-muted">
                  {embeddingProgress.processed.toLocaleString()} of{" "}
                  {embeddingProgress.total.toLocaleString()} chunks processed
                </p>
              </>
            )}
            <div>
              <Button
                type="button"
                variant="secondary"
                loading={reembed.isPending}
                disabled={embeddingBusy}
                onClick={() => reembed.mutate()}
              >
                Start re-embedding
              </Button>
            </div>
          </section>
        )}

        {(formError || save.isError) && (
          <p role="alert">
            {formError ??
              "Settings could not be saved. Check the values and try again."}
          </p>
        )}
        {testEmbedder.isError && (
          <p role="alert">The embedder test failed. Check its settings.</p>
        )}
        {testReranker.isError && (
          <p role="alert">The reranker test failed. Check its settings.</p>
        )}
        {reembed.isError && (
          <p role="alert">Re-embedding could not be queued. Try again.</p>
        )}
        <div>
          <Button type="submit" loading={save.isPending}>
            Save settings
          </Button>
        </div>
      </form>
      <OidcSettingsSection />
    </div>
  );
}

function Field({
  label,
  htmlFor,
  children,
}: {
  label: string;
  htmlFor: string;
  children: React.ReactNode;
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={htmlFor}>{label}</Label>
      {children}
    </div>
  );
}
