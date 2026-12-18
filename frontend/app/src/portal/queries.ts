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
  if (principal === "public") return "Everyone, also anonymous visitors";
  const [kind, ...rest] = principal.split(":");
  const words: Record<string, string> = {
    role: "Role",
    group: "Group",
    src: "Source group",
    user: "Person",
  };
  return kind && words[kind] ? `${words[kind]} ${rest.join(":")}` : principal;
}

// --- People & roles (task 4.4) ------------------------------------------------------

export type Person = Schema<"PersonOut">;
export type PersonDetail = Schema<"PersonDetail">;
export type Group = Schema<"GroupOut">;
export type Role = Schema<"RoleOut">;
export type RoleDetail = Schema<"RoleDetail">;
export type ViewAs = Schema<"ViewAsOut">;
export type AccessExplanation = Schema<"AccessExplanationOut">;

export const peopleQuery = (q: string) =>
  queryOptions({
    queryKey: ["people", { q }],
    queryFn: () =>
      call(
        api.GET("/api/admin/people", {
          params: { query: { q: q.trim() || undefined, limit: 500 } },
        }),
      ),
  });

export const personQuery = (userId: string) =>
  queryOptions({
    queryKey: ["people", userId],
    queryFn: () =>
      call(
        api.GET("/api/admin/people/{user_id}", {
          params: { path: { user_id: userId } },
        }),
      ),
  });

export const groupsQuery = queryOptions({
  queryKey: ["groups"],
  queryFn: () => call(api.GET("/api/admin/people/groups")),
});

export const groupQuery = (groupId: string) =>
  queryOptions({
    queryKey: ["groups", groupId],
    queryFn: () =>
      call(
        api.GET("/api/admin/people/groups/{group_id}", {
          params: { path: { group_id: groupId } },
        }),
      ),
  });

export const rolesQuery = queryOptions({
  queryKey: ["roles"],
  queryFn: () => call(api.GET("/api/admin/roles")),
});

export const roleQuery = (roleId: string) =>
  queryOptions({
    queryKey: ["roles", roleId],
    queryFn: () =>
      call(
        api.GET("/api/admin/roles/{role_id}", {
          params: { path: { role_id: roleId } },
        }),
      ),
  });

export const accessExplanationQuery = (documentId: string) =>
  queryOptions({
    queryKey: ["documents", documentId, "access"],
    queryFn: () =>
      call(
        api.GET("/api/admin/documents/{document_id}/access", {
          params: { path: { document_id: documentId } },
        }),
      ),
    // While the worker applies a rule change, check again until it is done.
    refetchInterval: (query) =>
      query.state.data?.update_pending ? REFRESH_MS : false,
  });

/** A person's name for lists: "Asha Rao (asha@example.com)", or the email alone. */
export function personLabel(person: {
  email: string;
  display_name?: string | null;
}): string {
  return person.display_name
    ? `${person.display_name} (${person.email})`
    : person.email;
}

/** Account status words and tones (DESIGN §17.1: words, never colour alone). */
export const PERSON_STATUS: Record<
  string,
  { label: string; tone: "neutral" | "success" | "warning" }
> = {
  active: { label: "Active", tone: "success" },
  suspended: { label: "Suspended", tone: "warning" },
  deleted: { label: "Deleted", tone: "neutral" },
};

export type OidcSettings = Schema<"OidcSettingsOut">;

export const oidcSettingsQuery = queryOptions({
  queryKey: ["settings", "oidc"],
  queryFn: () => call(api.GET("/api/admin/settings/oidc")),
});

// --- Personal data sets (task 4.5) --------------------------------------------------

export type Dataset = Schema<"DatasetOut">;
export type DatasetField = Schema<"FieldIn">;
export type DatasetImport = Schema<"ImportOut">;

export const datasetsQuery = queryOptions({
  queryKey: ["datasets"],
  queryFn: () => call(api.GET("/api/admin/datasets")),
});

export const unmatchedRowsQuery = (datasetId: string) =>
  queryOptions({
    queryKey: ["datasets", datasetId, "unmatched"],
    queryFn: () =>
      call(
        api.GET("/api/admin/datasets/{dataset_id}/unmatched", {
          params: { path: { dataset_id: datasetId } },
        }),
      ),
  });

// --- AI models (task 6.2) ---------------------------------------------------------------

export type ModelProvider = Schema<"ProviderOut">;
export type ModelProfile = Schema<"ProfileOut">;
export type ModelUsage = Schema<"UsageOut">;
export type OllamaStatus = Schema<"OllamaOut">;

export const modelProvidersQuery = queryOptions({
  queryKey: ["models", "providers"],
  queryFn: () => call(api.GET("/api/admin/models/providers")),
});

export const modelProfilesQuery = queryOptions({
  queryKey: ["models", "profiles"],
  queryFn: () => call(api.GET("/api/admin/models/profiles")),
});

export const modelUsageQuery = (days: number) =>
  queryOptions({
    queryKey: ["models", "usage", days],
    queryFn: () =>
      call(api.GET("/api/admin/models/usage", { params: { query: { days } } })),
  });

/** Ollama at a provider's address (or the default one); refreshes while downloading. */
export const ollamaQuery = (providerId: string | null) =>
  queryOptions({
    queryKey: ["models", "ollama", providerId],
    queryFn: () =>
      call(
        api.GET("/api/admin/models/ollama", {
          params: { query: providerId ? { provider_id: providerId } : {} },
        }),
      ),
    refetchInterval: (query) =>
      (query.state.data?.pulls ?? []).some(
        (p) => p.status === "queued" || p.status === "running",
      )
        ? REFRESH_MS
        : false,
  });

// --- General settings (task 6.2) --------------------------------------------------------

export type AssistantSettings = Schema<"AssistantSettingsOut">;
export type EmailSettings = Schema<"EmailOut">;
export type RetentionSettings = Schema<"RetentionSettings">;

export const assistantSettingsQuery = queryOptions({
  queryKey: ["settings", "assistant"],
  queryFn: () => call(api.GET("/api/admin/settings/assistant")),
});

export const emailSettingsQuery = queryOptions({
  queryKey: ["settings", "email"],
  queryFn: () => call(api.GET("/api/admin/settings/email")),
});

export const retentionSettingsQuery = queryOptions({
  queryKey: ["settings", "retention"],
  queryFn: () => call(api.GET("/api/admin/settings/retention")),
});

// The memory policy text on the consent card (task 9.1).
export type MemoryPolicy = Schema<"MemoryPolicyOut">;

export const memoryPolicyQuery = queryOptions({
  queryKey: ["settings", "memory-policy"],
  queryFn: () => call(api.GET("/api/admin/settings/memory-policy")),
});

// --- Audit (task 6.2) -------------------------------------------------------------------

export type AuditEntry = Schema<"AuditEntry">;

export interface AuditFilters {
  q?: string;
  action?: string;
  actor?: string;
  since?: string; // ISO date-time
  until?: string;
  limit?: number;
  offset?: number;
}

export const auditQuery = (filters: AuditFilters) =>
  queryOptions({
    queryKey: ["audit", filters],
    queryFn: () =>
      call(api.GET("/api/admin/audit", { params: { query: filters } })),
  });

export const auditActionsQuery = queryOptions({
  queryKey: ["audit", "actions"],
  queryFn: () => call(api.GET("/api/admin/audit/actions")),
});

// --- Widgets (task 7.3) --------------------------------------------------------------------

export type Widget = Schema<"WidgetOut">;

export const widgetsQuery = queryOptions({
  queryKey: ["widgets"],
  queryFn: () => call(api.GET("/api/admin/widgets")),
});

export const widgetQuery = (widgetId: string) =>
  queryOptions({
    queryKey: ["widgets", widgetId],
    queryFn: () =>
      call(
        api.GET("/api/admin/widgets/{widget_id}", {
          params: { path: { widget_id: widgetId } },
        }),
      ),
  });

// --- Handover (task 10.4) ----------------------------------------------------------------

export type HandoverPage = Schema<"HandoverPage">;
export type HandoverSettings = Schema<"HandoverSettings">;
export type Agent = Schema<"AgentOut">;

export const handoverQuery = queryOptions({
  queryKey: ["handover"],
  queryFn: () => call(api.GET("/api/admin/handover")),
});

export const agentsQuery = queryOptions({
  queryKey: ["handover", "agents"],
  queryFn: () => call(api.GET("/api/admin/handover/agents")),
});

// --- Tools (task 8.3) --------------------------------------------------------------------

export type Tool = Schema<"ToolOut">;
export type RemoteTool = Schema<"McpToolOut">;

export const toolsQuery = queryOptions({
  queryKey: ["tools"],
  queryFn: () => call(api.GET("/api/admin/tools")),
});
