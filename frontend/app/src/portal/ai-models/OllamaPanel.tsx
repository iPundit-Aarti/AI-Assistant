// Ollama (DESIGN §12): if it responds at the provider's address (or the default one),
// list the installed models and download new ones. Downloads run in the background.
import {
  Badge,
  Button,
  Input,
  Label,
  Progress,
  Skeleton,
  api,
  call,
  toast,
} from "@lumen/shared";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { type ModelProvider, ollamaQuery } from "../queries";

const GB = 1024 ** 3;

function size(bytes: number): string {
  return bytes >= GB
    ? `${(bytes / GB).toFixed(1)} GB`
    : `${Math.round(bytes / 1024 ** 2)} MB`;
}

export function OllamaPanel({ provider }: { provider: ModelProvider | null }) {
  const queryClient = useQueryClient();
  const status = useQuery(ollamaQuery(provider?.id ?? null));
  const [model, setModel] = useState("");
  const pull = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/admin/models/ollama/pull", {
          body: { model: model.trim(), provider_id: provider?.id ?? null },
        }),
      ),
    onSuccess: (job) => {
      toast.success(`Downloading ${job.model}.`);
      setModel("");
      void queryClient.invalidateQueries({ queryKey: ["models", "ollama"] });
    },
  });
  const data = status.data;
  const headingId = `ollama-${provider?.id ?? "default"}`;

  return (
    <section
      aria-labelledby={headingId}
      className="flex flex-col gap-4 rounded-card border border-border bg-surface-raised p-6"
    >
      <div className="flex flex-col gap-1">
        <h2 id={headingId} className="text-heading font-semibold">
          Ollama{provider ? `: ${provider.name}` : " on this server"}
        </h2>
        <p className="text-small text-muted">
          For development and customers who run models themselves. Add an Ollama
          provider to use these models in a profile, written as{" "}
          <code>ollama_chat/&lt;model&gt;</code>.
        </p>
      </div>
      {status.isPending ? (
        <Skeleton className="h-16" />
      ) : status.isError ? (
        <p role="alert" className="text-danger-text">
          Ollama's status could not be loaded: {status.error.message}
        </p>
      ) : !data?.reachable ? (
        <p className="text-muted">
          Ollama isn't responding at {data?.base_url}.
        </p>
      ) : (
        <>
          <p>
            <Badge variant="accent">Running</Badge>{" "}
            <span className="text-small text-muted">at {data.base_url}</span>
          </p>
          {data.models.length === 0 ? (
            <p className="text-muted">No models are installed yet.</p>
          ) : (
            <ul aria-label="Installed models" className="flex flex-col gap-1">
              {data.models.map((m) => (
                <li key={m.name} className="flex flex-wrap gap-2">
                  <span className="font-medium">{m.name}</span>
                  <span className="text-small text-muted">
                    {size(m.size)} · use as <code>{m.litellm_model}</code>
                  </span>
                </li>
              ))}
            </ul>
          )}
          <form
            aria-label="Download a model"
            className="flex flex-wrap items-end gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              if (model.trim()) pull.mutate();
            }}
          >
            <div className="flex flex-col gap-1">
              <Label htmlFor={`${headingId}-model`}>Model to download</Label>
              <Input
                id={`${headingId}-model`}
                value={model}
                placeholder="qwen3:4b"
                onChange={(event) => setModel(event.target.value)}
              />
            </div>
            <Button
              type="submit"
              disabled={!model.trim()}
              loading={pull.isPending}
            >
              Download
            </Button>
            {pull.isError && (
              <p role="alert" className="w-full text-danger-text">
                The download could not start: {pull.error.message}
              </p>
            )}
          </form>
        </>
      )}
      {(data?.pulls ?? []).length > 0 && (
        <ul aria-label="Downloads" className="flex flex-col gap-3">
          {data?.pulls.map((job) => (
            <li key={job.job_id} className="flex flex-col gap-1">
              <span>
                <span className="font-medium">{job.model}</span>{" "}
                <span className="text-small text-muted">
                  {job.status === "failed"
                    ? `failed: ${job.error ?? "unknown error"}`
                    : job.status === "done"
                      ? "downloaded"
                      : job.progress}
                </span>
              </span>
              {(job.status === "running" || job.status === "queued") &&
                job.total > 0 && (
                  <Progress
                    label={`Downloading ${job.model}`}
                    value={(job.completed / job.total) * 100}
                  />
                )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
