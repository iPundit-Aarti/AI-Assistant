// The portal's Tools section (task 8.3, DESIGN §13, §17.3 Tools): MCP servers and HTTP
// tools, enable per tool, who can use it, the confirmation setting and a test panel.
// Tools use a service account in v1 (assumption A8): restrict sensitive ones by role.
import {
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
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Skeleton,
  StatusChip,
  Switch,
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
import { type FormEvent, type ReactNode, useState } from "react";

import { ConfirmDelete } from "../ai-models/ConfirmDelete";
import {
  type RemoteTool,
  type Tool,
  principalLabel,
  toolsQuery,
} from "../queries";
import {
  argumentsTemplate,
  headerLines,
  headerText,
  jsonObject,
  parametersFor,
  principalsFromText,
} from "./tools";

const METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"] as const;
const who = (allowed: string[]) =>
  allowed.map(principalLabel).join(", ") || "Nobody";

export function ToolsPage() {
  const tools = useQuery(toolsQuery);
  const [editing, setEditing] = useState<Tool | "new" | null>(null);
  const [addingMcp, setAddingMcp] = useState(false);
  const [testing, setTesting] = useState<Tool | null>(null);
  const actions = (
    <>
      <Button variant="secondary" onClick={() => setEditing("new")}>
        Add HTTP tool
      </Button>
      <Button onClick={() => setAddingMcp(true)}>Add MCP tools</Button>
    </>
  );

  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-6">
      <PageHeader
        title="Tools"
        description="Live data the assistant can fetch while answering, like parts and revisions from CAD. Tools use one service account, so limit sensitive ones to the roles that need them."
        actions={actions}
      />
      {tools.isPending ? (
        <Skeleton className="h-32" />
      ) : tools.isError ? (
        <p role="alert">Tools could not be loaded. Refresh and try again.</p>
      ) : tools.data.length === 0 ? (
        <EmptyState
          title="No tools yet"
          description="Connect an MCP server and choose its tools, or describe one HTTP API call."
          action={actions}
        />
      ) : (
        <ToolTable tools={tools.data} onEdit={setEditing} onTest={setTesting} />
      )}
      {editing !== null && (
        <ToolDialog
          tool={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
        />
      )}
      {addingMcp && <McpDialog onClose={() => setAddingMcp(false)} />}
      {testing && (
        <TestDialog tool={testing} onClose={() => setTesting(null)} />
      )}
    </div>
  );
}

function ToolTable({
  tools,
  onEdit,
  onTest,
}: {
  tools: Tool[];
  onEdit: (tool: Tool) => void;
  onTest: (tool: Tool) => void;
}) {
  const queryClient = useQueryClient();
  const change = useMutation({
    mutationFn: ({ tool, enabled }: { tool: Tool; enabled: boolean }) =>
      call(
        api.PATCH("/api/admin/tools/{tool_id}", {
          params: { path: { tool_id: tool.id } },
          body: { enabled },
        }),
      ),
    onSuccess: (tool) => {
      toast.success(`${tool.name} is ${tool.enabled ? "on" : "off"}.`);
      return queryClient.invalidateQueries({ queryKey: ["tools"] });
    },
    onError: (error) =>
      toast.error(`The tool could not be changed: ${error.message}`),
  });
  const remove = useMutation({
    mutationFn: (tool: Tool) =>
      call(
        api.DELETE("/api/admin/tools/{tool_id}", {
          params: { path: { tool_id: tool.id } },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["tools"] }),
    onError: (error) =>
      toast.error(`The tool could not be deleted: ${error.message}`),
  });

  return (
    <Table aria-label="Tools">
      <TableHeader>
        <TableRow>
          <TableHead>Tool</TableHead>
          <TableHead>Kind</TableHead>
          <TableHead>Who can use it</TableHead>
          <TableHead>Before it runs</TableHead>
          <TableHead>On</TableHead>
          <TableHead>
            <span className="sr-only">Actions</span>
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {tools.map((tool) => (
          <TableRow key={tool.id}>
            <TableCell>
              <div className="flex flex-col gap-0.5">
                <span className="font-medium">{tool.name}</span>
                <span className="line-clamp-2 text-small text-muted">
                  {tool.description}
                </span>
              </div>
            </TableCell>
            <TableCell>{tool.kind === "mcp" ? "MCP" : "HTTP"}</TableCell>
            <TableCell>{who(tool.allowed)}</TableCell>
            <TableCell>
              {tool.needs_confirmation ? "Asks the person" : "Runs directly"}
            </TableCell>
            <TableCell>
              <Switch
                checked={tool.enabled}
                disabled={change.isPending}
                aria-label={`Offer ${tool.name} to the assistant`}
                onCheckedChange={(enabled) => change.mutate({ tool, enabled })}
              />
            </TableCell>
            <TableCell>
              <div className="flex justify-end gap-2">
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => onTest(tool)}
                >
                  Test
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => onEdit(tool)}
                >
                  Edit
                </Button>
                <ConfirmDelete
                  title={`Delete ${tool.name}?`}
                  description="The assistant stops using it from the next question on. This can't be undone; its stored secrets are deleted too."
                  pending={remove.isPending}
                  onConfirm={(close) =>
                    remove.mutate(tool, { onSuccess: close })
                  }
                />
              </div>
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

/** A labelled field with optional help text under it. */
function Field({
  id,
  label,
  help,
  children,
}: {
  id: string;
  label: string;
  help?: string;
  children: ReactNode;
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      {children}
      {help && (
        <p id={`${id}-help`} className="text-small text-muted">
          {help}
        </p>
      )}
    </div>
  );
}

/** Who may use the tool and whether it asks first: the same for MCP and HTTP tools. */
function AccessFields({
  allowed,
  setAllowed,
  confirm,
  setConfirm,
}: {
  allowed: string;
  setAllowed: (value: string) => void;
  confirm: boolean;
  setConfirm: (value: boolean) => void;
}) {
  return (
    <>
      <Field
        id="tool-allowed"
        label="Who can use it"
        help='Comma-separated, like "role:engineering" or "everyone". Nobody when empty.'
      >
        <Input
          id="tool-allowed"
          value={allowed}
          aria-describedby="tool-allowed-help"
          onChange={(event) => setAllowed(event.target.value)}
        />
      </Field>
      <div className="flex items-start gap-3">
        <Switch
          id="tool-confirm"
          checked={confirm}
          onCheckedChange={setConfirm}
          aria-describedby="tool-confirm-help"
        />
        <div className="flex flex-col gap-0.5">
          <Label htmlFor="tool-confirm">Ask the person before each call</Label>
          <p id="tool-confirm-help" className="text-small text-muted">
            Turn on for anything that creates, changes or deletes data.
          </p>
        </div>
      </div>
    </>
  );
}

/** Add an HTTP tool (tool = null) or edit any tool. */
function ToolDialog({
  tool,
  onClose,
}: {
  tool: Tool | null;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const config = (tool?.config ?? {}) as Record<string, unknown>;
  const isHttp = !tool || tool.kind === "http";
  const [name, setName] = useState(tool?.name ?? "");
  const [description, setDescription] = useState(tool?.description ?? "");
  const [method, setMethod] = useState(String(config.method ?? "GET"));
  const [url, setUrl] = useState(String(config.url ?? ""));
  const [parameters, setParameters] = useState(
    config.parameters ? JSON.stringify(config.parameters, null, 2) : "",
  );
  const [headers, setHeaders] = useState(headerText(config.headers));
  const [privateNetwork, setPrivateNetwork] = useState(
    config.allow_private_network === true,
  );
  const [secrets, setSecrets] = useState("");
  const [removeSecrets, setRemoveSecrets] = useState(false);
  const [allowed, setAllowed] = useState(
    (tool?.allowed ?? ["everyone"]).join(", "),
  );
  const [confirm, setConfirm] = useState(tool?.needs_confirmation ?? false);
  const [problem, setProblem] = useState<string | null>(null);

  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      tool
        ? call(
            api.PATCH("/api/admin/tools/{tool_id}", {
              params: { path: { tool_id: tool.id } },
              body,
            }),
          )
        : call(
            api.POST("/api/admin/tools", {
              body: { enabled: true, ...body } as Schema<"ToolIn">,
            }),
          ),
    onSuccess: async (saved) => {
      toast.success(`${saved.name} saved.`);
      await queryClient.invalidateQueries({ queryKey: ["tools"] });
      onClose();
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    setProblem(null);
    const body: Record<string, unknown> = {
      name: name.trim(),
      description: description.trim(),
      allowed: principalsFromText(allowed),
      needs_confirmation: confirm,
    };
    if (isHttp) {
      const schema = jsonObject(parameters, null);
      const headerValues = headerLines(headers);
      if (schema.error !== undefined)
        return setProblem(`Parameters: ${schema.error}`);
      if (headerValues.error !== undefined)
        return setProblem(`Headers: ${headerValues.error}`);
      body.config = {
        method,
        url: url.trim(),
        parameters: schema.value ?? parametersFor(url),
        ...(Object.keys(headerValues.value).length
          ? { headers: headerValues.value }
          : {}),
        ...(privateNetwork ? { allow_private_network: true } : {}),
      };
    }
    const secretValues = headerLines(secrets);
    if (secretValues.error !== undefined)
      return setProblem(`Secrets: ${secretValues.error}`);
    if (removeSecrets) body.secrets = {};
    else if (Object.keys(secretValues.value).length)
      body.secrets = secretValues.value;
    if (!tool) body.kind = "http";
    save.mutate(body);
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
        <form className="flex flex-col gap-5" onSubmit={submit}>
          <DialogHeader>
            <DialogTitle>
              {tool ? `Edit ${tool.name}` : "Add HTTP tool"}
            </DialogTitle>
            <DialogDescription>
              {isHttp
                ? "One API call. Write {name} in the address for each value the assistant fills in."
                : "This tool comes from an MCP server. Its connection stays as it is."}
            </DialogDescription>
          </DialogHeader>
          <Field
            id="tool-name"
            label="Name"
            help="The name the assistant calls it by: letters, digits, _ or -."
          >
            <Input
              id="tool-name"
              value={name}
              maxLength={64}
              placeholder="get_part_price"
              aria-describedby="tool-name-help"
              onChange={(event) => setName(event.target.value)}
            />
          </Field>
          <Field
            id="tool-description"
            label="What it does"
            help="The assistant reads this to decide when to use the tool."
          >
            <Textarea
              id="tool-description"
              value={description}
              maxLength={1000}
              aria-describedby="tool-description-help"
              onChange={(event) => setDescription(event.target.value)}
            />
          </Field>
          {isHttp && (
            <>
              <div className="grid gap-3 sm:grid-cols-[8rem_1fr]">
                <Field id="tool-method" label="Method">
                  <Select value={method} onValueChange={setMethod}>
                    <SelectTrigger id="tool-method">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {METHODS.map((value) => (
                        <SelectItem key={value} value={value}>
                          {value}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </Field>
                <Field
                  id="tool-url"
                  label="Address"
                  help="Values go in the path or query only, never in the host."
                >
                  <Input
                    id="tool-url"
                    value={url}
                    placeholder="https://plm.example.com/api/parts/{id}"
                    aria-describedby="tool-url-help"
                    onChange={(event) => setUrl(event.target.value)}
                  />
                </Field>
              </div>
              <Field
                id="tool-parameters"
                label="Parameters (JSON schema)"
                help="Empty: one text value per {name} in the address. Other values go in the query (GET, DELETE) or the JSON body."
              >
                <Textarea
                  id="tool-parameters"
                  value={parameters}
                  rows={6}
                  className="font-mono text-small"
                  aria-describedby="tool-parameters-help"
                  onChange={(event) => setParameters(event.target.value)}
                />
              </Field>
              <Field
                id="tool-headers"
                label="Headers"
                help='One per line, like "Accept: application/json". Put keys and tokens under Secrets.'
              >
                <Textarea
                  id="tool-headers"
                  value={headers}
                  rows={2}
                  className="font-mono text-small"
                  aria-describedby="tool-headers-help"
                  onChange={(event) => setHeaders(event.target.value)}
                />
              </Field>
              <div className="flex items-start gap-3">
                <Switch
                  id="tool-private"
                  checked={privateNetwork}
                  onCheckedChange={setPrivateNetwork}
                  aria-describedby="tool-private-help"
                />
                <div className="flex flex-col gap-0.5">
                  <Label htmlFor="tool-private">
                    Allow a private network address
                  </Label>
                  <p id="tool-private-help" className="text-small text-muted">
                    Off: addresses inside your network (10.x, 192.168.x,
                    localhost) are blocked. Turn on only for a trusted intranet
                    API.
                  </p>
                </div>
              </div>
            </>
          )}
          <Field
            id="tool-secrets"
            label="Secrets"
            help={`Sent as headers, one per line, like "Authorization: Bearer …". Stored encrypted and never shown again.${tool?.has_secrets ? " Leave empty to keep the stored ones." : ""}`}
          >
            <Textarea
              id="tool-secrets"
              value={secrets}
              rows={2}
              className="font-mono text-small"
              autoComplete="off"
              disabled={removeSecrets}
              aria-describedby="tool-secrets-help"
              onChange={(event) => setSecrets(event.target.value)}
            />
          </Field>
          {tool?.has_secrets && (
            <div className="flex items-center gap-2">
              <Checkbox
                id="tool-remove-secrets"
                checked={removeSecrets}
                onCheckedChange={(checked) =>
                  setRemoveSecrets(checked === true)
                }
              />
              <Label htmlFor="tool-remove-secrets">
                Remove the stored secrets
              </Label>
            </div>
          )}
          <AccessFields
            allowed={allowed}
            setAllowed={setAllowed}
            confirm={confirm}
            setConfirm={setConfirm}
          />
          {(problem ?? save.error) && (
            <p role="alert" className="text-danger-text">
              {problem ?? `The tool could not be saved: ${save.error?.message}`}
            </p>
          )}
          <DialogFooter>
            <Button type="button" variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Button
              type="submit"
              loading={save.isPending}
              disabled={
                !name.trim() || !description.trim() || (isHttp && !url.trim())
              }
            >
              {tool ? "Save tool" : "Add tool"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** Connect to an MCP server, list its tools, add the chosen ones (one row each). */
function McpDialog({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient();
  const [transport, setTransport] = useState<"url" | "command">("url");
  const [url, setUrl] = useState("");
  const [command, setCommand] = useState("");
  const [args, setArgs] = useState("");
  const [secrets, setSecrets] = useState("");
  const [chosen, setChosen] = useState<Set<string>>(new Set());
  const [allowed, setAllowed] = useState("everyone");
  const [confirm, setConfirm] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const server = (): Record<string, unknown> =>
    transport === "url"
      ? { url: url.trim() }
      : {
          command: command.trim(),
          args: args
            .split("\n")
            .map((arg) => arg.trim())
            .filter(Boolean),
        };
  const secretValues = () => headerLines(secrets);

  const connect = useMutation({
    mutationFn: () => {
      const values = secretValues();
      if (values.error !== undefined) throw new Error(values.error);
      return call(
        api.POST("/api/admin/tools/mcp/tools", {
          body: { ...server(), secrets: values.value },
        }),
      );
    },
    onSuccess: (found) => setChosen(new Set(found.map((tool) => tool.name))),
  });

  const add = useMutation({
    mutationFn: async (tools: RemoteTool[]) => {
      const values = secretValues();
      const stored = values.error === undefined ? values.value : {};
      for (const remote of tools) {
        await call(
          api.POST("/api/admin/tools", {
            body: {
              kind: "mcp",
              name: remote.name,
              description: remote.description || remote.name,
              config: {
                ...server(),
                tool: remote.name,
                parameters: remote.parameters,
              },
              allowed: principalsFromText(allowed),
              needs_confirmation: confirm,
              ...(Object.keys(stored).length ? { secrets: stored } : {}),
              enabled: true,
            },
          }),
        );
      }
      return tools.length;
    },
    onSuccess: async (count) => {
      toast.success(`${count} ${count === 1 ? "tool" : "tools"} added.`);
      await queryClient.invalidateQueries({ queryKey: ["tools"] });
      onClose();
    },
    onError: () => queryClient.invalidateQueries({ queryKey: ["tools"] }),
  });

  const found = connect.data ?? [];

  function submitConnect(event: FormEvent) {
    event.preventDefault();
    setProblem(null);
    connect.mutate();
  }

  function submitAdd(event: FormEvent) {
    event.preventDefault();
    setProblem(null);
    const tools = found.filter((tool) => chosen.has(tool.name));
    if (tools.length === 0) return setProblem("Choose at least one tool.");
    add.mutate(tools);
  }

  function toggle(name: string, on: boolean) {
    const next = new Set(chosen);
    if (on) next.add(name);
    else next.delete(name);
    setChosen(next);
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Add MCP tools</DialogTitle>
          <DialogDescription>
            Connect to the MCP server, then choose which of its tools the
            assistant may use.
          </DialogDescription>
        </DialogHeader>
        <form className="flex flex-col gap-4" onSubmit={submitConnect}>
          <Field id="mcp-transport" label="Connection">
            <Select
              value={transport}
              onValueChange={(value) =>
                setTransport(value as "url" | "command")
              }
            >
              <SelectTrigger id="mcp-transport">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="url">
                  Web address (streamable HTTP)
                </SelectItem>
                <SelectItem value="command">
                  Local command (local runs only)
                </SelectItem>
              </SelectContent>
            </Select>
          </Field>
          {transport === "url" ? (
            <Field id="mcp-url" label="Server address">
              <Input
                id="mcp-url"
                value={url}
                placeholder="https://cad.example.com/mcp"
                onChange={(event) => setUrl(event.target.value)}
              />
            </Field>
          ) : (
            <>
              <Field id="mcp-command" label="Command">
                <Input
                  id="mcp-command"
                  value={command}
                  placeholder="python"
                  onChange={(event) => setCommand(event.target.value)}
                />
              </Field>
              <Field id="mcp-args" label="Arguments" help="One per line.">
                <Textarea
                  id="mcp-args"
                  value={args}
                  rows={2}
                  className="font-mono text-small"
                  aria-describedby="mcp-args-help"
                  onChange={(event) => setArgs(event.target.value)}
                />
              </Field>
            </>
          )}
          <Field
            id="mcp-secrets"
            label="Secrets"
            help={
              transport === "url"
                ? 'Sent as headers, one per line, like "Authorization: Bearer …". Stored encrypted.'
                : 'Given to the command as environment variables, one per line, like "API_KEY: …".'
            }
          >
            <Textarea
              id="mcp-secrets"
              value={secrets}
              rows={2}
              autoComplete="off"
              className="font-mono text-small"
              aria-describedby="mcp-secrets-help"
              onChange={(event) => setSecrets(event.target.value)}
            />
          </Field>
          {connect.isError && (
            <p role="alert" className="text-danger-text">
              {connect.error.message} Check the address and secrets, then
              connect again.
            </p>
          )}
          <div>
            <Button
              type="submit"
              variant={found.length ? "secondary" : "primary"}
              loading={connect.isPending}
              disabled={transport === "url" ? !url.trim() : !command.trim()}
            >
              {connect.isPending
                ? "Connecting (up to 20 s)"
                : "Connect and list tools"}
            </Button>
          </div>
        </form>
        {connect.isSuccess && (
          <form
            className="flex flex-col gap-4 border-t border-border pt-4"
            onSubmit={submitAdd}
          >
            {found.length === 0 ? (
              <p>The server answered but offers no tools.</p>
            ) : (
              <fieldset className="flex flex-col gap-2">
                <legend className="mb-2 font-medium">
                  Tools on this server ({found.length})
                </legend>
                {found.map((remote) => (
                  <div key={remote.name} className="flex items-start gap-2">
                    <Checkbox
                      id={`mcp-tool-${remote.name}`}
                      className="mt-1"
                      checked={chosen.has(remote.name)}
                      onCheckedChange={(checked) =>
                        toggle(remote.name, checked === true)
                      }
                    />
                    <Label
                      htmlFor={`mcp-tool-${remote.name}`}
                      className="flex flex-col"
                    >
                      <span className="font-medium">{remote.name}</span>
                      <span className="text-small font-normal text-muted">
                        {remote.description}
                      </span>
                    </Label>
                  </div>
                ))}
              </fieldset>
            )}
            <AccessFields
              allowed={allowed}
              setAllowed={setAllowed}
              confirm={confirm}
              setConfirm={setConfirm}
            />
            {(problem ?? add.error) && (
              <p role="alert" className="text-danger-text">
                {problem ??
                  `Not every tool could be added: ${add.error?.message}`}
              </p>
            )}
            <DialogFooter>
              <Button type="button" variant="secondary" onClick={onClose}>
                Cancel
              </Button>
              <Button
                type="submit"
                loading={add.isPending}
                disabled={chosen.size === 0}
              >
                Add {chosen.size} {chosen.size === 1 ? "tool" : "tools"}
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}

/** The test panel: check the connection, or run the tool once with typed arguments. */
function TestDialog({ tool, onClose }: { tool: Tool; onClose: () => void }) {
  const [text, setText] = useState(() =>
    argumentsTemplate((tool.config as Record<string, unknown>).parameters),
  );
  const [problem, setProblem] = useState<string | null>(null);
  const check = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/admin/tools/{tool_id}/check", {
          params: { path: { tool_id: tool.id } },
        }),
      ),
  });
  const run = useMutation({
    mutationFn: (args: Record<string, unknown>) =>
      call(
        api.POST("/api/admin/tools/{tool_id}/test", {
          params: { path: { tool_id: tool.id } },
          body: { arguments: args },
        }),
      ),
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    setProblem(null);
    const args = jsonObject(text);
    if (args.error !== undefined) return setProblem(args.error);
    run.mutate(args.value ?? {});
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
        <form className="flex flex-col gap-4" onSubmit={submit}>
          <DialogHeader>
            <DialogTitle>Test {tool.name}</DialogTitle>
            <DialogDescription>
              Runs the tool once, as the assistant would, and shows what the
              assistant would get (cut to size, personal data replaced).
              {tool.needs_confirmation &&
                " This tool may change data: running a test makes the change."}
            </DialogDescription>
          </DialogHeader>
          <div className="flex flex-wrap items-center gap-3">
            <Button
              type="button"
              variant="secondary"
              loading={check.isPending}
              onClick={() => check.mutate()}
            >
              Check connection
            </Button>
            {check.data && (
              <StatusChip
                tone={check.data.ok ? "success" : "danger"}
                role="status"
              >
                {check.data.message}
              </StatusChip>
            )}
            {check.isError && (
              <p role="alert" className="text-danger-text">
                The check could not run: {check.error.message}
              </p>
            )}
          </div>
          <Field id="test-arguments" label="Arguments (JSON)">
            <Textarea
              id="test-arguments"
              value={text}
              rows={6}
              className="font-mono text-small"
              onChange={(event) => setText(event.target.value)}
            />
          </Field>
          {(problem ?? run.error) && (
            <p role="alert" className="text-danger-text">
              {problem ?? `The test could not run: ${run.error?.message}`}
            </p>
          )}
          {run.data && (
            <section aria-label="Test result" className="flex flex-col gap-2">
              <StatusChip
                tone={run.data.ok ? "success" : "danger"}
                role="status"
              >
                {run.data.ok ? "Worked" : "Failed"} in {run.data.duration_ms} ms
              </StatusChip>
              <pre className="max-h-72 overflow-auto whitespace-pre-wrap rounded-control border border-border bg-surface-sunken p-3 font-mono text-small">
                {run.data.result}
              </pre>
            </section>
          )}
          <DialogFooter>
            <Button type="button" variant="secondary" onClick={onClose}>
              Close
            </Button>
            <Button type="submit" loading={run.isPending}>
              Run test
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
