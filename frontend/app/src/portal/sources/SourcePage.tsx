// One source (DESIGN §17.3): its documents (and uploads), folder-to-role rules with the
// folder tree, sync history and errors, and its settings.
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
  StatusChip,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  api,
  call,
} from "@lumen/shared";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "@tanstack/react-router";
import { type FormEvent, useState } from "react";

import {
  DOCUMENT_STATUS,
  type Folder,
  connectorTypesQuery,
  type Source,
  foldersQuery,
  principalLabel,
  rulesQuery,
  sourceDocumentsQuery,
  sourceJobsQuery,
  sourceQuery,
} from "../queries";
import { type JsonSchema, SchemaForm } from "./SchemaForm";
import { UploadPanel } from "./UploadPanel";
import { isLive, modeLabel } from "./website";

const who = (access: string[]) =>
  access.map(principalLabel).join(", ") || "Nobody";

function roleList(text: string): string[] {
  return text
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean)
    .map((k) => (k.includes(":") ? k : `role:${k}`));
}

export function SourcePage() {
  const { sourceId } = useParams({ from: "/portal/sources/$sourceId" });
  const source = useQuery(sourceQuery(sourceId));

  if (source.isPending) return <Skeleton className="mx-auto h-40 max-w-5xl" />;
  if (!source.data) {
    return (
      <EmptyState
        title="Source not found"
        description="It may have been deleted."
        action={
          <Button asChild variant="secondary">
            <Link to="/portal/sources">Back to sources</Link>
          </Button>
        }
      />
    );
  }
  const data = source.data;
  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-6">
      <PageHeader
        title={data.name}
        description={`${data.type === "upload" ? "Upload source" : data.type}${
          modeLabel(data.type, data.config)
            ? ` (${modeLabel(data.type, data.config)})`
            : ""
        } · ${who(data.default_access)} by default`}
        actions={
          data.type !== "upload" &&
          !isLive(data.config) && <SyncButton sourceId={sourceId} />
        }
      />
      <Tabs defaultValue="documents">
        <TabsList>
          <TabsTrigger value="documents">Documents</TabsTrigger>
          <TabsTrigger value="access">Access</TabsTrigger>
          <TabsTrigger value="activity">Activity</TabsTrigger>
          <TabsTrigger value="settings">Settings</TabsTrigger>
        </TabsList>
        <TabsContent value="documents" className="flex flex-col gap-6 pt-4">
          {data.type === "upload" && <UploadPanel sourceId={sourceId} />}
          <DocumentsTable sourceId={sourceId} />
        </TabsContent>
        <TabsContent value="access" className="pt-4">
          <AccessTab source={data} />
        </TabsContent>
        <TabsContent value="activity" className="pt-4">
          <ActivityTab source={data} />
        </TabsContent>
        <TabsContent value="settings" className="pt-4">
          <SettingsTab source={data} />
        </TabsContent>
      </Tabs>
    </div>
  );
}

function SyncButton({ sourceId }: { sourceId: string }) {
  const queryClient = useQueryClient();
  const sync = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/admin/sources/{source_id}/sync", {
          params: { path: { source_id: sourceId } },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["jobs"] }),
  });
  return (
    <Button
      variant="secondary"
      loading={sync.isPending}
      onClick={() => sync.mutate()}
    >
      {sync.isPending
        ? "Starting the sync…"
        : sync.data?.queued === false
          ? "Sync already waiting"
          : "Sync now"}
    </Button>
  );
}

function DocumentsTable({ sourceId }: { sourceId: string }) {
  const documents = useQuery(sourceDocumentsQuery(sourceId));
  const items = documents.data?.items ?? [];
  return (
    <section aria-labelledby="documents-title" className="flex flex-col gap-3">
      <h2 id="documents-title" className="text-heading font-semibold">
        Documents {documents.data ? `(${documents.data.total})` : ""}
      </h2>
      {documents.isPending ? (
        <Skeleton className="h-24" />
      ) : items.length === 0 ? (
        <p className="text-muted">No documents yet.</p>
      ) : (
        <Table aria-label="Documents">
          <TableHeader>
            <TableRow>
              <TableHead>File</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Who can see it</TableHead>
              <TableHead>Chunks</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {items.map((document) => {
              const status = DOCUMENT_STATUS[document.status] ?? {
                label: document.status,
                tone: "neutral" as const,
              };
              return (
                <TableRow key={document.id}>
                  <TableCell>
                    <Link
                      to="/portal/documents/$documentId"
                      params={{ documentId: document.id }}
                      className="break-all text-accent-text underline-offset-2 hover:underline"
                    >
                      {document.external_id}
                    </Link>
                    {document.error && (
                      <p className="text-small text-danger-text">
                        {document.error}
                      </p>
                    )}
                  </TableCell>
                  <TableCell>
                    <StatusChip tone={status.tone}>{status.label}</StatusChip>
                  </TableCell>
                  <TableCell>
                    {document.status === "queued" ||
                    document.status === "processing"
                      ? "Decided when processed"
                      : who(document.access)}
                  </TableCell>
                  <TableCell>{document.chunk_count}</TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      )}
    </section>
  );
}

function AccessTab({ source }: { source: Source }) {
  const queryClient = useQueryClient();
  const rules = useQuery(rulesQuery(source.id));
  const folders = useQuery(foldersQuery(source.id));
  const [folder, setFolder] = useState("");
  const [roles, setRoles] = useState("");
  const refresh = () =>
    Promise.all(
      ["rules", "folders", "documents", "sources"].map((key) =>
        queryClient.invalidateQueries({ queryKey: [key] }),
      ),
    );
  const add = useMutation({
    mutationFn: () => {
      const prefix = folder.trim().startsWith("/")
        ? folder.trim()
        : `/${folder.trim()}`;
      return call(
        api.POST("/api/admin/sources/{source_id}/access-rules", {
          params: { path: { source_id: source.id } },
          body: {
            path_prefix: prefix.endsWith("/") ? prefix : `${prefix}/`,
            access: roleList(roles),
          },
        }),
      );
    },
    onSuccess: async () => {
      setFolder("");
      setRoles("");
      await refresh();
    },
  });
  const remove = useMutation({
    mutationFn: (ruleId: string) =>
      call(
        api.DELETE("/api/admin/sources/{source_id}/access-rules/{rule_id}", {
          params: { path: { source_id: source.id, rule_id: ruleId } },
        }),
      ),
    onSuccess: refresh,
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    if (folder.trim() && roleList(roles).length) add.mutate();
  }

  return (
    <div className="grid gap-6 lg:grid-cols-[1fr_18rem]">
      <div className="flex flex-col gap-5">
        <p className="text-muted">
          Documents are visible to <strong>{who(source.default_access)}</strong>{" "}
          unless a folder rule says otherwise. The rule for the deepest matching
          folder wins; changes apply to existing documents at once.
        </p>
        <form
          onSubmit={submit}
          className="flex flex-wrap items-end gap-3 rounded-card border border-border bg-surface-raised p-4"
        >
          <div className="flex min-w-48 flex-1 flex-col gap-1.5">
            <Label htmlFor="rule-folder">Folder</Label>
            <Input
              id="rule-folder"
              value={folder}
              onChange={(e) => setFolder(e.target.value)}
              placeholder="/Finance/"
            />
          </div>
          <div className="flex min-w-48 flex-1 flex-col gap-1.5">
            <Label htmlFor="rule-roles">Roles</Label>
            <Input
              id="rule-roles"
              value={roles}
              onChange={(e) => setRoles(e.target.value)}
              placeholder="finance, managers"
            />
          </div>
          <Button
            type="submit"
            loading={add.isPending}
            disabled={!folder.trim() || roleList(roles).length === 0}
          >
            {add.isPending ? "Adding…" : "Add rule"}
          </Button>
        </form>
        {(rules.data ?? []).length === 0 ? (
          <p className="text-muted">No folder rules yet.</p>
        ) : (
          <Table aria-label="Folder rules">
            <TableHeader>
              <TableRow>
                <TableHead>Folder</TableHead>
                <TableHead>Who can see it</TableHead>
                <TableHead>
                  <span className="sr-only">Actions</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {(rules.data ?? []).map((rule) => (
                <TableRow key={rule.id}>
                  <TableCell className="font-mono">
                    {rule.path_prefix || "(whole source)"}
                  </TableCell>
                  <TableCell>{who(rule.access)}</TableCell>
                  <TableCell className="text-right">
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => remove.mutate(rule.id)}
                      aria-label={`Remove the rule for ${rule.path_prefix}`}
                    >
                      Remove
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </div>
      <section aria-labelledby="folders-title" className="flex flex-col gap-2">
        <h2 id="folders-title" className="text-heading font-semibold">
          Folders
        </h2>
        {folders.data && folders.data.children.length > 0 ? (
          <ul aria-label="Folders" className="flex flex-col gap-1">
            {folders.data.children.map((node) => (
              <FolderItem key={node.path} node={node} onPick={setFolder} />
            ))}
          </ul>
        ) : (
          <p className="text-small text-muted">
            Folders appear here once files are uploaded. You can add rules for
            folders before that.
          </p>
        )}
      </section>
    </div>
  );
}

function FolderItem({
  node,
  onPick,
}: {
  node: Folder;
  onPick: (path: string) => void;
}) {
  return (
    <li className="flex flex-col gap-1">
      <div className="flex items-center justify-between gap-2 rounded-control px-2 py-1 hover:bg-surface-hover">
        <Button
          variant="ghost"
          size="sm"
          onClick={() => onPick(node.path)}
          aria-label={`Use the folder ${node.path} for a rule`}
        >
          {node.name}
        </Button>
        <span className="text-small text-muted">
          {node.documents} {node.access ? `· ${who(node.access)}` : ""}
        </span>
      </div>
      {node.children.length > 0 && (
        <ul className="ml-4 flex flex-col gap-1 border-l border-border pl-2">
          {node.children.map((child) => (
            <FolderItem key={child.path} node={child} onPick={onPick} />
          ))}
        </ul>
      )}
    </li>
  );
}

function ActivityTab({ source }: { source: Source }) {
  const jobs = useQuery({
    ...sourceJobsQuery(source.id),
    enabled: source.type !== "upload",
  });
  const failed = useQuery({
    queryKey: ["documents", { source: source.id, status: "failed" }],
    queryFn: () =>
      call(
        api.GET("/api/admin/documents", {
          params: {
            query: { source_id: source.id, status: "failed", limit: 100 },
          },
        }),
      ),
  });
  return (
    <div className="flex flex-col gap-6">
      <section aria-labelledby="history-title" className="flex flex-col gap-2">
        <h2 id="history-title" className="text-heading font-semibold">
          Sync history
        </h2>
        {source.type === "upload" ? (
          <p className="text-muted">
            Uploads don't sync: files arrive when someone uploads them.
          </p>
        ) : (jobs.data ?? []).length === 0 ? (
          <p className="text-muted">
            No syncs yet. Use Sync now, or set a schedule in Settings.
          </p>
        ) : (
          <Table aria-label="Sync history">
            <TableHeader>
              <TableRow>
                <TableHead>Started</TableHead>
                <TableHead>Result</TableHead>
                <TableHead>Details</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {(jobs.data ?? []).map((job) => (
                <TableRow key={job.id}>
                  <TableCell>
                    {new Date(job.created_at).toLocaleString()}
                  </TableCell>
                  <TableCell>
                    <StatusChip
                      tone={
                        job.status === "done"
                          ? "success"
                          : job.status === "failed"
                            ? "danger"
                            : "working"
                      }
                    >
                      {
                        {
                          done: "Finished",
                          failed: "Failed",
                          queued: "Waiting",
                          running: "Running",
                        }[job.status]
                      }
                    </StatusChip>
                  </TableCell>
                  <TableCell className="text-small text-muted">
                    {job.last_error ?? ""}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </section>
      <section aria-labelledby="errors-title" className="flex flex-col gap-2">
        <h2 id="errors-title" className="text-heading font-semibold">
          Errors
        </h2>
        {(failed.data?.items ?? []).length === 0 ? (
          <p className="text-muted">No documents failed.</p>
        ) : (
          <ul className="flex flex-col gap-2">
            {(failed.data?.items ?? []).map((document) => (
              <li
                key={document.id}
                className="rounded-control border border-border p-2"
              >
                <p className="font-medium">{document.external_id}</p>
                <p className="text-small text-danger-text">{document.error}</p>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

function SettingsTab({ source }: { source: Source }) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [name, setName] = useState(source.name);
  const [access, setAccess] = useState(source.default_access.join(", "));
  const save = useMutation({
    mutationFn: () =>
      call(
        api.PATCH("/api/admin/sources/{source_id}", {
          params: { path: { source_id: source.id } },
          body: {
            name: name.trim(),
            default_access: access
              .split(",")
              .map((s) => s.trim())
              .filter(Boolean),
            confirm_no_personal_data: false,
          },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["sources"] }),
  });
  const preview = useQuery({
    queryKey: ["delete-preview", source.id],
    queryFn: () =>
      call(
        api.GET("/api/admin/sources/{source_id}/delete-preview", {
          params: { path: { source_id: source.id } },
        }),
      ),
  });
  const remove = useMutation({
    mutationFn: (documents: number) =>
      call(
        api.DELETE("/api/admin/sources/{source_id}", {
          params: { path: { source_id: source.id }, query: { documents } },
        }),
      ),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["sources"] });
      await navigate({ to: "/portal/sources" });
    },
  });

  return (
    <div className="flex flex-col gap-8">
      <form
        className="flex max-w-xl flex-col gap-4"
        onSubmit={(event) => {
          event.preventDefault();
          if (name.trim()) save.mutate();
        }}
      >
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="settings-name">Name</Label>
          <Input
            id="settings-name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            required
          />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="settings-access">Who can see it by default</Label>
          <Input
            id="settings-access"
            value={access}
            onChange={(e) => setAccess(e.target.value)}
            aria-describedby="settings-access-help"
          />
          <p id="settings-access-help" className="text-small text-muted">
            "everyone", or roles like "role:finance", separated by commas.
            Changes apply to existing documents at once. Now:{" "}
            {who(source.default_access)}.
          </p>
        </div>
        <div>
          <Button type="submit" loading={save.isPending}>
            {save.isPending ? "Saving…" : "Save changes"}
          </Button>
        </div>
      </form>
      {source.type !== "upload" && <ConnectionSettings source={source} />}
      <section
        aria-labelledby="delete-title"
        className="flex max-w-xl flex-col gap-3 rounded-card border border-danger p-4"
      >
        <h2 id="delete-title" className="text-heading font-semibold">
          Delete this source
        </h2>
        <p className="text-muted">
          All its documents and their search entries are removed. This can't be
          undone.
        </p>
        {(preview.data?.personal_records ?? 0) > 0 && (
          <p className="text-muted">
            Its personal data set and its{" "}
            {(preview.data?.personal_records ?? 0).toLocaleString()} personal
            records are removed too.
          </p>
        )}
        <DeleteButton
          documents={preview.data?.documents}
          pending={remove.isPending}
          onConfirm={(n) => remove.mutate(n)}
          name={source.name}
        />
      </section>
    </div>
  );
}

function DeleteButton({
  documents,
  pending,
  onConfirm,
  name,
}: {
  documents: number | undefined;
  pending: boolean;
  onConfirm: (documents: number) => void;
  name: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <div>
        <Button
          variant="danger"
          disabled={documents === undefined}
          onClick={() => setOpen(true)}
        >
          Delete source…
        </Button>
      </div>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Delete {name}?</DialogTitle>
          <DialogDescription>
            {documents} {documents === 1 ? "document" : "documents"} and their
            search entries will be removed. Stored files are removed after 7
            days.
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="secondary">Cancel</Button>
          </DialogClose>
          <Button
            variant="danger"
            loading={pending}
            onClick={() => documents !== undefined && onConfirm(documents)}
          >
            {pending
              ? "Deleting…"
              : `Delete ${documents} ${documents === 1 ? "document" : "documents"}`}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** Change a connected source's settings, then test them (pilot change 2026-12-23: a
 * broken website source could only be fixed by adding it again). Saved secrets stay
 * unless new ones are typed; they are never shown. */
function ConnectionSettings({ source }: { source: Source }) {
  const queryClient = useQueryClient();
  const types = useQuery(connectorTypesQuery);
  const type = types.data?.find((t) => t.type === source.type);
  const [config, setConfig] = useState<Record<string, unknown>>(source.config);
  const [secrets, setSecrets] = useState<Record<string, unknown>>({});
  const save = useMutation({
    mutationFn: async () => {
      const typed = Object.values(secrets).some(
        (v) => v !== undefined && v !== "",
      );
      await call(
        api.PATCH("/api/admin/sources/{source_id}", {
          params: { path: { source_id: source.id } },
          body: {
            config,
            ...(typed ? { secrets } : {}),
            confirm_no_personal_data: false,
          },
        }),
      );
      return call(
        api.POST("/api/admin/sources/{source_id}/test", {
          params: { path: { source_id: source.id } },
        }),
      );
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["sources"] }),
  });
  if (!type) return null;
  return (
    <form
      className="flex max-w-xl flex-col gap-4"
      aria-labelledby="connection-title"
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <h2 id="connection-title" className="text-heading font-semibold">
        Connection
      </h2>
      <SchemaForm
        schema={type.settings_schema as JsonSchema}
        values={config}
        onChange={setConfig}
      />
      <SchemaForm
        schema={type.secrets_schema as JsonSchema}
        values={secrets}
        onChange={setSecrets}
        secret
      />
      <p className="text-small text-muted">
        Saved passwords and headers are kept unless you type new ones.
      </p>
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" loading={save.isPending}>
          {save.isPending ? "Saving and testing…" : "Save and test"}
        </Button>
        {save.data && (
          <StatusChip tone={save.data.ok ? "success" : "danger"}>
            {save.data.message}
          </StatusChip>
        )}
      </div>
    </form>
  );
}
