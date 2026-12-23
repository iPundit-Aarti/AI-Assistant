// Web search providers (pilot part C1): the search services live answers may use, tried
// in order. Keys are stored encrypted and never shown again; a blank key keeps the saved
// one. Test runs one search and counts against the daily limit.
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
  PageHeader,
  Skeleton,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  api,
  call,
  toast,
} from "@lumen/shared";
import type { Schema } from "@lumen/shared";
import {
  queryOptions,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { type FormEvent, useState } from "react";

import { ConfirmDelete } from "../ai-models/ConfirmDelete";
import {
  WEB_KINDS,
  type WebKind,
  type WebProviderForm,
  webKindLabel,
  webProviderBody,
} from "./webProviders";

type WebProvider = Schema<"WebProviderOut">;
type TestResult = Schema<"WebProviderTestOut">;

const KEY = ["web-providers"];
const SELECT =
  "min-h-10 rounded-control border border-border bg-surface px-3 py-2 text-text";

const webProvidersQuery = queryOptions({
  queryKey: KEY,
  queryFn: () => call(api.GET("/api/admin/web-providers")),
});

const BREAKER: Record<string, string> = {
  closed: "Working",
  open: "Paused after errors",
  trial: "Trying again",
};

export function WebProvidersPage() {
  const providers = useQuery(webProvidersQuery);
  const [editing, setEditing] = useState<WebProvider | "new" | null>(null);
  const items = providers.data ?? [];

  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-6">
      <PageHeader
        title="Web search"
        description="Search services that live answers may use, tried from the lowest order number. Questions about a person never go to them."
      />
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
          title="No web search providers yet"
          description="Add your own SearXNG server, or a hosted service such as Serper or Jina."
        />
      ) : (
        <Table aria-label="Web search providers">
          <TableHeader>
            <TableRow>
              <TableHead>Order</TableHead>
              <TableHead>Name</TableHead>
              <TableHead>Kind</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Used today</TableHead>
              <TableHead>
                <span className="sr-only">Actions</span>
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {items.map((provider) => (
              <TableRow key={provider.id}>
                <TableCell>{provider.priority}</TableCell>
                <TableCell className="font-medium">{provider.name}</TableCell>
                <TableCell>
                  {webKindLabel(provider.kind)}
                  {typeof provider.config.endpoint === "string" && (
                    <div className="text-small text-muted">
                      {provider.config.endpoint}
                    </div>
                  )}
                </TableCell>
                <TableCell>
                  {provider.enabled ? (
                    <Badge>
                      {BREAKER[provider.breaker] ?? provider.breaker}
                    </Badge>
                  ) : (
                    <span className="text-muted">Off</span>
                  )}
                </TableCell>
                <TableCell>
                  {provider.used_today}
                  {provider.daily_limit !== null &&
                    ` of ${provider.daily_limit}`}
                </TableCell>
                <TableCell className="text-right">
                  <div className="flex justify-end gap-2">
                    <TestProvider provider={provider} />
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

function TestProvider({ provider }: { provider: WebProvider }) {
  const queryClient = useQueryClient();
  const [result, setResult] = useState<TestResult | null>(null);
  const test = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/admin/web-providers/{provider_id}/test", {
          params: { path: { provider_id: provider.id } },
          body: { query: "Lumen test search" },
        }),
      ),
    onSuccess: (data) => {
      setResult(data);
      void queryClient.invalidateQueries({ queryKey: KEY });
    },
    onError: (error) => toast.error(error.message),
  });
  return (
    <>
      <Button
        variant="secondary"
        size="sm"
        loading={test.isPending}
        onClick={() => test.mutate()}
      >
        Test
      </Button>
      <Dialog
        open={result !== null}
        onOpenChange={(open) => !open && setResult(null)}
      >
        {result !== null && (
          <DialogContent>
            <DialogHeader>
              <DialogTitle>
                {result.ok
                  ? `${provider.name} works`
                  : `${provider.name} didn't answer`}
              </DialogTitle>
              <DialogDescription>{result.message}</DialogDescription>
            </DialogHeader>
            {result.results && result.results.length > 0 && (
              <ul className="flex list-disc flex-col gap-1 pl-5">
                {result.results.map((hit) => (
                  <li key={hit.url}>
                    {hit.title}
                    <div className="text-small text-muted break-all">
                      {hit.url}
                    </div>
                  </li>
                ))}
              </ul>
            )}
            <DialogFooter>
              <Button variant="secondary" onClick={() => setResult(null)}>
                Close
              </Button>
            </DialogFooter>
          </DialogContent>
        )}
      </Dialog>
    </>
  );
}

function DeleteProvider({ provider }: { provider: WebProvider }) {
  const queryClient = useQueryClient();
  const remove = useMutation({
    mutationFn: () =>
      call(
        api.DELETE("/api/admin/web-providers/{provider_id}", {
          params: { path: { provider_id: provider.id } },
        }),
      ),
    onSuccess: () => {
      toast.success(`Provider ${provider.name} deleted.`);
      void queryClient.invalidateQueries({ queryKey: KEY });
    },
    onError: (error) => toast.error(error.message),
  });
  return (
    <ConfirmDelete
      title={`Delete ${provider.name}?`}
      description="Its saved key and usage counts are deleted too. This can't be undone."
      pending={remove.isPending}
      onConfirm={(close) => remove.mutate(undefined, { onSuccess: close })}
    />
  );
}

function initialForm(provider: WebProvider | null): WebProviderForm {
  const endpoint = provider?.config.endpoint;
  return {
    kind:
      provider && provider.kind in WEB_KINDS
        ? (provider.kind as WebKind)
        : "searxng",
    name: provider?.name ?? "",
    enabled: provider?.enabled ?? true,
    priority: String(provider?.priority ?? 100),
    dailyLimit:
      provider?.daily_limit === null || provider?.daily_limit === undefined
        ? ""
        : String(provider.daily_limit),
    endpoint: typeof endpoint === "string" ? endpoint : "",
    allowPrivateNetwork: provider?.config.allow_private_network === true,
    apiKey: "",
    removeKey: false,
  };
}

function ProviderDialog({
  provider,
  onDone,
}: {
  provider: WebProvider | null;
  onDone: () => void;
}) {
  const queryClient = useQueryClient();
  const [form, setForm] = useState<WebProviderForm>(() =>
    initialForm(provider),
  );
  const [problem, setProblem] = useState<string | null>(null);
  const info = WEB_KINDS[form.kind];
  const keySaved = provider?.secret_names.includes("api_key") ?? false;
  const update = (values: Partial<WebProviderForm>) =>
    setForm({ ...form, ...values });

  const save = useMutation({
    mutationFn: (body: Schema<"WebProviderIn">) =>
      provider
        ? call(
            api.PUT("/api/admin/web-providers/{provider_id}", {
              params: { path: { provider_id: provider.id } },
              body,
            }),
          )
        : call(api.POST("/api/admin/web-providers", { body })),
    onSuccess: (saved) => {
      toast.success(`Provider ${saved.name} saved.`);
      void queryClient.invalidateQueries({ queryKey: KEY });
      onDone();
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    const result = webProviderBody(form, provider !== null);
    if (result.error !== undefined) {
      setProblem(result.error);
      return;
    }
    setProblem(null);
    save.mutate(result.value);
  }

  return (
    <DialogContent>
      <form onSubmit={submit} className="flex flex-col gap-4">
        <DialogHeader>
          <DialogTitle>
            {provider ? `Edit ${provider.name}` : "Add a web search provider"}
          </DialogTitle>
          <DialogDescription>{info.help}</DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="web-kind">Kind</Label>
          <select
            id="web-kind"
            className={SELECT}
            value={form.kind}
            onChange={(event) =>
              update({ kind: event.target.value as WebKind })
            }
          >
            {Object.entries(WEB_KINDS).map(([key, value]) => (
              <option key={key} value={key}>
                {value.label}
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="web-name">Name</Label>
          <Input
            id="web-name"
            value={form.name}
            onChange={(event) => update({ name: event.target.value })}
            placeholder="Company SearXNG"
          />
        </div>
        {info.endpoint !== "none" && (
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="web-endpoint">
              Address{info.endpoint === "optional" ? " (optional)" : ""}
            </Label>
            <Input
              id="web-endpoint"
              value={form.endpoint}
              placeholder={info.endpointPlaceholder}
              onChange={(event) => update({ endpoint: event.target.value })}
            />
          </div>
        )}
        {info.endpoint !== "none" && (
          <div className="flex flex-col gap-1">
            <div className="flex items-center gap-2">
              <Checkbox
                id="web-private"
                checked={form.allowPrivateNetwork}
                onCheckedChange={(checked) =>
                  update({ allowPrivateNetwork: checked === true })
                }
              />
              <Label htmlFor="web-private">Allow private network</Label>
            </div>
            {form.allowPrivateNetwork && (
              <p className="text-small text-warning-text">
                Only for a trusted service inside your company network.
              </p>
            )}
          </div>
        )}
        {info.key !== "none" && (
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="web-key">
              API key{info.key === "optional" ? " (if needed)" : ""}
            </Label>
            <Input
              id="web-key"
              type="password"
              autoComplete="off"
              value={form.apiKey}
              disabled={form.removeKey}
              placeholder={
                keySaved ? "Saved. Leave blank to keep it." : undefined
              }
              onChange={(event) => update({ apiKey: event.target.value })}
            />
          </div>
        )}
        {keySaved && (
          <div className="flex items-center gap-2">
            <Checkbox
              id="web-remove-key"
              checked={form.removeKey}
              onCheckedChange={(checked) =>
                update({ removeKey: checked === true })
              }
            />
            <Label htmlFor="web-remove-key">Remove the saved key</Label>
          </div>
        )}
        <div className="grid grid-cols-2 gap-4">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="web-priority">Order</Label>
            <Input
              id="web-priority"
              inputMode="numeric"
              value={form.priority}
              onChange={(event) => update({ priority: event.target.value })}
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="web-limit">Daily limit</Label>
            <Input
              id="web-limit"
              inputMode="numeric"
              value={form.dailyLimit}
              placeholder="No limit"
              onChange={(event) => update({ dailyLimit: event.target.value })}
            />
          </div>
        </div>
        <div className="flex items-center gap-2">
          <Checkbox
            id="web-enabled"
            checked={form.enabled}
            onCheckedChange={(checked) => update({ enabled: checked === true })}
          />
          <Label htmlFor="web-enabled">Use this provider</Label>
        </div>
        {(problem ?? save.error) && (
          <p role="alert" className="text-danger-text">
            {problem ??
              `The provider could not be saved: ${save.error?.message}`}
          </p>
        )}
        <DialogFooter>
          <Button type="button" variant="secondary" onClick={onDone}>
            Cancel
          </Button>
          <Button type="submit" loading={save.isPending}>
            Save provider
          </Button>
        </DialogFooter>
      </form>
    </DialogContent>
  );
}
