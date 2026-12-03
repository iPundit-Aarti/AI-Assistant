// What the portal reads from the API (TanStack Query). Lists that change while files are
// processed refresh by themselves while anything is still waiting.
import { api, call } from "@lumen/shared";
import type { Schema } from "@lumen/shared";
import { queryOptions } from "@tanstack/react-query";

export type Source = Schema<"SourceOut">;
export type Document = Schema<"DocumentOut">;
export type Rule = Schema<"RuleOut">;
export type Folder = Schema<"FolderNode">;
export type Job = Schema<"JobOut">;
export type ConnectorType = Schema<"ConnectorTypeOut">;
export type SearchIngestSettings = Schema<"SettingsOut">;

const REFRESH_MS = 3000;
const WAITING = new Set(["queued", "processing"]);

export const sourcesQuery = queryOptions({
  queryKey: ["sources"],
  queryFn: () => call(api.GET("/api/admin/sources")),
  refetchInterval: (query) => {
    const sources = query.state.data ?? [];
    const waiting = sources.some(
      (s) =>
        (s.document_counts.queued ?? 0) + (s.document_counts.processing ?? 0) >
        0,
    );
    return waiting ? REFRESH_MS : false;
  },
});

export const sourceQuery = (sourceId: string) =>
  queryOptions({
    queryKey: ["sources", sourceId],
    queryFn: () =>
      call(
        api.GET("/api/admin/sources/{source_id}", {
          params: { path: { source_id: sourceId } },
        }),
      ),
  });

export const connectorTypesQuery = queryOptions({
  queryKey: ["connector-types"],
  queryFn: () => call(api.GET("/api/admin/connector-types")),
  staleTime: Infinity,
});

export const sourceDocumentsQuery = (sourceId: string) =>
  queryOptions({
    queryKey: ["documents", { source: sourceId }],
    queryFn: () =>
      call(
        api.GET("/api/admin/documents", {
          params: { query: { source_id: sourceId, limit: 200 } },
        }),
      ),
    refetchInterval: (query) =>
      (query.state.data?.items ?? []).some((d) => WAITING.has(d.status))
        ? REFRESH_MS
        : false,
  });

export interface DocumentFilters {
  source_id?: string;
  status?: Document["status"];
  pii_status?: Document["pii_status"];
  q?: string;
  limit?: number;
  offset?: number;
}

export const documentsQuery = (filters: DocumentFilters = {}) =>
  queryOptions({
    queryKey: ["documents", filters],
    queryFn: () =>
      call(
        api.GET("/api/admin/documents", {
          params: {
            query: {
              ...filters,
              limit: filters.limit ?? 50,
            },
          },
        }),
      ),
    refetchInterval: (query) =>
      (query.state.data?.items ?? []).some((d) => WAITING.has(d.status))
        ? REFRESH_MS
        : false,
  });

export const documentQuery = (documentId: string) =>
  queryOptions({
    queryKey: ["documents", documentId],
    queryFn: () =>
      call(
        api.GET("/api/admin/documents/{document_id}", {
          params: { path: { document_id: documentId } },
        }),
      ),
    refetchInterval: (query) =>
      query.state.data && WAITING.has(query.state.data.status)
        ? REFRESH_MS
        : false,
  });

export const reviewQuery = queryOptions({
  queryKey: ["review"],
  queryFn: () =>
    call(api.GET("/api/admin/review", { params: { query: { limit: 200 } } })),
  refetchInterval: REFRESH_MS,
});

export const rulesQuery = (sourceId: string) =>
  queryOptions({
    queryKey: ["rules", sourceId],
    queryFn: () =>
      call(
        api.GET("/api/admin/sources/{source_id}/access-rules", {
          params: { path: { source_id: sourceId } },
        }),
      ),
  });

export const foldersQuery = (sourceId: string) =>
  queryOptions({
    queryKey: ["folders", sourceId],
    queryFn: () =>
      call(
        api.GET("/api/admin/sources/{source_id}/folders", {
          params: { path: { source_id: sourceId } },
        }),
      ),
  });

export const sourceJobsQuery = (sourceId: string) =>
  queryOptions({
    queryKey: ["jobs", { source: sourceId }],
    queryFn: () =>
      call(
        api.GET("/api/admin/jobs", {
          params: {
            query: { source_id: sourceId, status: "recent", limit: 20 },
          },
        }),
      ),
  });

export const waitingJobsQuery = queryOptions({
  queryKey: ["jobs", "waiting"],
  queryFn: () =>
    call(
      api.GET("/api/admin/jobs", {
        params: { query: { status: "waiting", limit: 500 } },
      }),
    ),
  refetchInterval: (query) =>
    (query.state.data ?? []).length > 0 ? REFRESH_MS : false,
});

export const searchIngestSettingsQuery = queryOptions({
  queryKey: ["settings", "search-ingest"],
  queryFn: () => call(api.GET("/api/admin/settings/search-ingest")),
  refetchInterval: (query) =>
    ["queued", "running"].includes(query.state.data?.reembed?.status ?? "")
      ? REFRESH_MS
      : false,
});

/** Status words and tones for documents (DESIGN §17.1: words, never colour alone). */
export const DOCUMENT_STATUS: Record<
  string,
  {
    label: string;
    tone: "neutral" | "working" | "success" | "warning" | "danger";
  }
> = {
  queued: { label: "Waiting", tone: "neutral" },
  processing: { label: "Processing", tone: "working" },
  indexed: { label: "Indexed", tone: "success" },
  held: { label: "Held for review", tone: "warning" },
  failed: { label: "Failed", tone: "danger" },
  deleted: { label: "Deleted", tone: "neutral" },
  excluded: { label: "Excluded", tone: "neutral" },
};

/** Principals in plain words ("role:finance" -> "Role finance"); unknown kinds as they are. */
export function principalLabel(principal: string): string {
  if (principal === "everyone") return "Everyone";
  const [kind, ...rest] = principal.split(":");
  const words: Record<string, string> = {
    role: "Role",
    group: "Group",
    user: "Person",
  };
  return kind && words[kind] ? `${words[kind]} ${rest.join(":")}` : principal;
}

export type OidcSettings = Schema<"OidcSettingsOut">;

export const oidcSettingsQuery = queryOptions({
  queryKey: ["settings", "oidc"],
  queryFn: () => call(api.GET("/api/admin/settings/oidc")),
});
