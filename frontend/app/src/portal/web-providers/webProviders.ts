// Web search providers (pilot part C1): what each kind needs, and the request body the
// form sends (lumen/api/admin_web_providers.py checks the same rules).
import type { Schema } from "@lumen/shared";

export type WebKind = Schema<"WebProviderIn">["kind"];
export type WebProviderBody = Schema<"WebProviderIn">;

export interface WebKindInfo {
  label: string;
  endpoint: "required" | "optional" | "none";
  endpointPlaceholder?: string;
  key: "required" | "optional" | "none";
  readsPages: boolean;
  help: string;
}

export const WEB_KINDS: Record<WebKind, WebKindInfo> = {
  searxng: {
    label: "SearXNG (self-hosted)",
    endpoint: "required",
    endpointPlaceholder: "https://searx.internal.example.com",
    key: "none",
    readsPages: false,
    help: "Your own SearXNG server with the JSON format turned on.",
  },
  serper: {
    label: "Serper (Google results)",
    endpoint: "none",
    key: "required",
    readsPages: false,
    help: "Hosted. Search results and snippets only.",
  },
  jina: {
    label: "Jina (search and page reader)",
    endpoint: "none",
    key: "required",
    readsPages: true,
    help: "Hosted. Can also read whole pages.",
  },
  you: {
    label: "You.com",
    endpoint: "none",
    key: "required",
    readsPages: false,
    help: "Hosted. Search results and snippets only.",
  },
  firecrawl: {
    label: "Firecrawl (search and page reader)",
    endpoint: "optional",
    endpointPlaceholder: "Leave empty for firecrawl.dev",
    key: "optional",
    readsPages: true,
    help: "Hosted, or your own server. The hosted service needs an API key.",
  },
  custom: {
    label: "Custom search service",
    endpoint: "required",
    endpointPlaceholder: "https://search.internal.example.com/api",
    key: "optional",
    readsPages: false,
    help: 'Called as GET <address>?q=…&limit=…; must answer {"results": [{"title", "url", "snippet"}]}.',
  },
};

export function webKindLabel(kind: string): string {
  return kind in WEB_KINDS ? WEB_KINDS[kind as WebKind].label : kind;
}

export interface WebProviderForm {
  kind: WebKind;
  name: string;
  enabled: boolean;
  priority: string;
  dailyLimit: string;
  endpoint: string;
  allowPrivateNetwork: boolean;
  apiKey: string;
  removeKey: boolean;
}

/** The body to send, or a plain error. On an edit, a blank key keeps the saved one. */
export function webProviderBody(
  form: WebProviderForm,
  editing: boolean,
):
  | { value: WebProviderBody; error?: undefined }
  | { value?: undefined; error: string } {
  const name = form.name.trim();
  if (!name) return { error: "Give the provider a name." };
  const priority = form.priority.trim() === "" ? 100 : Number(form.priority);
  if (!Number.isInteger(priority) || priority < 0) {
    return { error: "Order must be a whole number, 0 or more." };
  }
  const limitText = form.dailyLimit.trim();
  const dailyLimit = limitText === "" ? null : Number(limitText);
  if (
    dailyLimit !== null &&
    (!Number.isInteger(dailyLimit) || dailyLimit < 0)
  ) {
    return {
      error: "Daily limit must be a whole number, or empty for no limit.",
    };
  }
  const info = WEB_KINDS[form.kind];
  const endpoint = info.endpoint === "none" ? "" : form.endpoint.trim();
  if (info.endpoint === "required" && !endpoint) {
    return { error: "This kind of provider needs its address." };
  }
  if (endpoint && !/^https?:\/\//i.test(endpoint)) {
    return { error: "The address must start with http:// or https://." };
  }
  const config: Record<string, unknown> = {};
  if (endpoint) config.endpoint = endpoint;
  if (endpoint && form.allowPrivateNetwork) config.allow_private_network = true;
  const key = info.key === "none" ? "" : form.apiKey.trim();
  const body: WebProviderBody = {
    kind: form.kind,
    name,
    enabled: form.enabled,
    priority,
    daily_limit: dailyLimit,
    config,
  };
  if (form.removeKey) body.secrets = {};
  else if (key) body.secrets = { api_key: key };
  else if (!editing) body.secrets = {};
  return { value: body };
}
