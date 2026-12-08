// Personal data sets (task 4.5, DESIGN §5.3, §17.3): records only their owner can read,
// such as leave balances. Set one up, import a CSV/XLSX file (or link a SQL source in
// personal dataset mode), and see the rows whose email matched nobody. Values are never
// shown here: only counts and row keys.
import {
  ApiError,
  Badge,
  Button,
  Checkbox,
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
  Textarea,
  api,
  apiUrl,
  call,
  getCsrfToken,
} from "@lumen/shared";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import {
  type Dataset,
  type DatasetField,
  type DatasetImport,
  datasetsQuery,
  sourcesQuery,
  unmatchedRowsQuery,
} from "../queries";

const FIELD_TYPES = ["text", "number", "date", "boolean"] as const;
const SELECT =
  "h-9 rounded-control border border-border-control bg-surface-raised px-3 text-body";

function emptyField(): DatasetField {
  return {
    name: "",
    label: "",
    type: "text",
    description: "",
    sensitive: false,
  };
}

function roleList(text: string): string[] {
  return text
    .split(",")
    .map((value) => value.trim())
    .filter(Boolean)
    .map((value) => (value.startsWith("role:") ? value : `role:${value}`));
}

/** The list of personal data sets, a form to add one, and the chosen one's details. */
export function DatasetsPage() {
  const datasets = useQuery(datasetsQuery);
  const [chosen, setChosen] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const items = datasets.data ?? [];
  const current = items.find((d) => d.id === chosen) ?? null;

  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-6">
      <PageHeader
        title="Personal data sets"
        description="Records only their owner can read, such as leave balances or payslips. They are encrypted and never searchable as documents."
        actions={
          <Button onClick={() => setAdding(true)} disabled={adding}>
            Add a data set
          </Button>
        }
      />
      {adding && (
        <NewDataset
          onDone={(id) => {
            setAdding(false);
            if (id) setChosen(id);
          }}
        />
      )}
      {datasets.isPending ? (
        <Skeleton className="h-32" />
      ) : datasets.isError ? (
        <p role="alert" className="text-danger-text">
          The data sets could not be loaded: {datasets.error.message}
        </p>
      ) : items.length === 0 ? (
        !adding && (
          <EmptyState
            title="No personal data sets yet"
            description="Add one, then import a CSV or XLSX file where each row has the owner's email."
          />
        )
      ) : (
        <Table aria-label="Personal data sets">
          <TableHeader>
            <TableRow>
              <TableHead>Name</TableHead>
              <TableHead>Comes from</TableHead>
              <TableHead>Records</TableHead>
              <TableHead>People</TableHead>
              <TableHead>Unmatched rows</TableHead>
              <TableHead>Last import</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {items.map((dataset) => (
              <TableRow key={dataset.id}>
                <TableCell>
                  <Button
                    variant="ghost"
                    size="sm"
                    aria-pressed={dataset.id === chosen}
                    onClick={() => setChosen(dataset.id)}
                  >
                    {dataset.name}
                  </Button>
                </TableCell>
                <TableCell>{dataset.source_name ?? "Uploaded files"}</TableCell>
                <TableCell>{dataset.records.toLocaleString()}</TableCell>
                <TableCell>{dataset.people.toLocaleString()}</TableCell>
                <TableCell>
                  {dataset.unmatched > 0 ? (
                    <Badge variant="accent">
                      {dataset.unmatched.toLocaleString()}
                    </Badge>
                  ) : (
                    "None"
                  )}
                </TableCell>
                <TableCell>
                  {dataset.last_import_at
                    ? new Date(dataset.last_import_at).toLocaleString()
                    : "Never"}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      {current && (
        <DatasetDetail
          key={current.id}
          dataset={current}
          onDeleted={() => setChosen(null)}
        />
      )}
    </div>
  );
}

/** The form to set up a data set. */
function NewDataset({ onDone }: { onDone: (id: string | null) => void }) {
  const queryClient = useQueryClient();
  const sources = useQuery(sourcesQuery);
  const sqlSources = (sources.data ?? []).filter(
    (s) => s.type === "sql_database" && s.config.mode === "personal_dataset",
  );
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [sourceId, setSourceId] = useState("");
  const [ownerColumn, setOwnerColumn] = useState("email");
  const [keyColumn, setKeyColumn] = useState("");
  const [roles, setRoles] = useState("");
  const [fields, setFields] = useState<DatasetField[]>([emptyField()]);
  const create = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/admin/datasets", {
          body: {
            name: name.trim(),
            description: description.trim(),
            connector_id: sourceId || null,
            owner_match_column: ownerColumn.trim(),
            key_column: sourceId ? null : keyColumn.trim() || null,
            fields: fields.map((f) => ({
              ...f,
              name: f.name.trim(),
              label: f.label.trim() || f.name.trim(),
            })),
            admin_roles: roleList(roles),
          },
        }),
      ),
    onSuccess: async (dataset) => {
      await queryClient.invalidateQueries({ queryKey: ["datasets"] });
      onDone(dataset.id);
    },
  });
  const setField = (index: number, change: Partial<DatasetField>) =>
    setFields((current) =>
      current.map((f, i) => (i === index ? { ...f, ...change } : f)),
    );

  return (
    <form
      aria-labelledby="new-dataset-title"
      className="flex flex-col gap-4 rounded-card border border-border p-4"
      onSubmit={(event) => {
        event.preventDefault();
        create.mutate();
      }}
    >
      <h2 id="new-dataset-title" className="text-heading font-semibold">
        New personal data set
      </h2>
      <div className="grid gap-4 md:grid-cols-2">
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="dataset-name">Name</Label>
          <Input
            id="dataset-name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="leave_balances"
            aria-describedby="dataset-name-help"
            required
          />
          <p id="dataset-name-help" className="text-small text-muted">
            Lowercase letters, digits and underscores. The assistant uses this
            name.
          </p>
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="dataset-source">Comes from</Label>
          <select
            id="dataset-source"
            className={SELECT}
            value={sourceId}
            onChange={(e) => setSourceId(e.target.value)}
          >
            <option value="">Uploaded CSV or XLSX files</option>
            {sqlSources.map((s) => (
              <option key={s.id} value={s.id}>
                SQL source: {s.name}
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-1.5 md:col-span-2">
          <Label htmlFor="dataset-description">What it holds</Label>
          <Textarea
            id="dataset-description"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="Each employee's remaining leave days per leave type."
            aria-describedby="dataset-description-help"
            required
          />
          <p id="dataset-description-help" className="text-small text-muted">
            The assistant reads this to know when to use the data set.
          </p>
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="dataset-owner">Column with the owner's email</Label>
          <Input
            id="dataset-owner"
            value={ownerColumn}
            onChange={(e) => setOwnerColumn(e.target.value)}
            required
          />
        </div>
        {!sourceId && (
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="dataset-key">Column that identifies each row</Label>
            <Input
              id="dataset-key"
              value={keyColumn}
              onChange={(e) => setKeyColumn(e.target.value)}
              placeholder="employee_id"
              required
            />
          </div>
        )}
        <div className="flex flex-col gap-1.5 md:col-span-2">
          <Label htmlFor="dataset-roles">
            Roles that may look up other people's records
          </Label>
          <Input
            id="dataset-roles"
            value={roles}
            onChange={(e) => setRoles(e.target.value)}
            placeholder="hr_admin"
            aria-describedby="dataset-roles-help"
          />
          <p id="dataset-roles-help" className="text-small text-muted">
            Separated by commas. Leave empty so that everyone sees only their
            own records. Every lookup asks for a reason and is audited.
          </p>
        </div>
      </div>
      <fieldset className="flex flex-col gap-3">
        <legend className="font-semibold">Fields the assistant may use</legend>
        {fields.map((field, index) => (
          <div
            key={index}
            className="grid items-end gap-2 md:grid-cols-[1fr_1fr_8rem_2fr_auto_auto]"
          >
            <div className="flex flex-col gap-1">
              <Label htmlFor={`field-name-${index}`}>Column</Label>
              <Input
                id={`field-name-${index}`}
                value={field.name}
                onChange={(e) => setField(index, { name: e.target.value })}
                required
              />
            </div>
            <div className="flex flex-col gap-1">
              <Label htmlFor={`field-label-${index}`}>Label</Label>
              <Input
                id={`field-label-${index}`}
                value={field.label}
                onChange={(e) => setField(index, { label: e.target.value })}
              />
            </div>
            <div className="flex flex-col gap-1">
              <Label htmlFor={`field-type-${index}`}>Type</Label>
              <select
                id={`field-type-${index}`}
                className={SELECT}
                value={field.type}
                onChange={(e) =>
                  setField(index, {
                    type: e.target.value as DatasetField["type"],
                  })
                }
              >
                {FIELD_TYPES.map((type) => (
                  <option key={type} value={type}>
                    {type}
                  </option>
                ))}
              </select>
            </div>
            <div className="flex flex-col gap-1">
              <Label htmlFor={`field-description-${index}`}>Description</Label>
              <Input
                id={`field-description-${index}`}
                value={field.description}
                onChange={(e) =>
                  setField(index, { description: e.target.value })
                }
              />
            </div>
            <div className="flex h-9 items-center gap-2">
              <Checkbox
                id={`field-sensitive-${index}`}
                checked={field.sensitive}
                onCheckedChange={(checked) =>
                  setField(index, { sensitive: checked === true })
                }
              />
              <Label htmlFor={`field-sensitive-${index}`}>Sensitive</Label>
            </div>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={fields.length === 1}
              onClick={() =>
                setFields((current) => current.filter((_, i) => i !== index))
              }
            >
              Remove
            </Button>
          </div>
        ))}
        <div>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => setFields((current) => [...current, emptyField()])}
          >
            Add a field
          </Button>
        </div>
      </fieldset>
      {create.isError && (
        <p role="alert" className="text-danger-text">
          The data set could not be saved: {create.error.message}
        </p>
      )}
      <div className="flex gap-2">
        <Button type="submit" disabled={create.isPending}>
          Save
        </Button>
        <Button type="button" variant="secondary" onClick={() => onDone(null)}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

async function importFile(
  datasetId: string,
  file: File,
): Promise<DatasetImport> {
  const form = new FormData();
  form.append("file", file, file.name);
  const response = await fetch(
    apiUrl(`/api/admin/datasets/${datasetId}/import`),
    {
      method: "POST",
      body: form,
      headers: { "X-CSRF-Token": getCsrfToken() ?? "" },
    },
  );
  const body = (await response.json()) as Record<string, unknown>;
  if (!response.ok) {
    throw new ApiError(
      response.status,
      String(body.code ?? "error"),
      String(body.message ?? "The file could not be imported."),
    );
  }
  return body as unknown as DatasetImport;
}

/** One data set: import, unmatched rows, delete. */
function DatasetDetail({
  dataset,
  onDeleted,
}: {
  dataset: Dataset;
  onDeleted: () => void;
}) {
  const queryClient = useQueryClient();
  const unmatched = useQuery(unmatchedRowsQuery(dataset.id));
  const [file, setFile] = useState<File | null>(null);
  const [report, setReport] = useState<DatasetImport | null>(null);
  const [confirming, setConfirming] = useState(false);
  const upload = useMutation({
    mutationFn: (chosen: File) => importFile(dataset.id, chosen),
    onSuccess: async (result) => {
      setReport(result);
      setFile(null);
      await queryClient.invalidateQueries({ queryKey: ["datasets"] });
    },
  });
  const remove = useMutation({
    mutationFn: () =>
      call(
        api.DELETE("/api/admin/datasets/{dataset_id}", {
          params: { path: { dataset_id: dataset.id } },
        }),
      ),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["datasets"] });
      onDeleted();
    },
  });
  const rows = unmatched.data ?? [];

  return (
    <section
      aria-labelledby="dataset-title"
      className="flex flex-col gap-6 rounded-card border border-border p-4"
    >
      <div className="flex flex-col gap-1">
        <h2 id="dataset-title" className="text-heading font-semibold">
          {dataset.name}
        </h2>
        <p className="text-muted">{dataset.description}</p>
        <p className="text-small text-muted">
          Owner column: {dataset.owner_match_column}
          {dataset.key_column ? ` · Row key: ${dataset.key_column}` : ""} ·
          Fields: {dataset.fields.map((f) => f.label).join(", ")} · Lookups by:{" "}
          {dataset.admin_roles.length
            ? dataset.admin_roles.join(", ")
            : "nobody"}
        </p>
      </div>

      {dataset.connector_id ? (
        <p>
          Rows come from the SQL source <strong>{dataset.source_name}</strong>.
          Use <strong>Sync now</strong> on its source page to update them.
        </p>
      ) : (
        <form
          className="flex flex-col gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            if (file) upload.mutate(file);
          }}
        >
          <Label htmlFor="dataset-file">Import a CSV or XLSX file</Label>
          <p id="dataset-file-help" className="text-small text-muted">
            The file replaces the data set: rows missing from it are removed.
            The first row must hold the column names.
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <input
              id="dataset-file"
              type="file"
              accept=".csv,.xlsx"
              aria-describedby="dataset-file-help"
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            />
            <Button type="submit" disabled={!file || upload.isPending}>
              {upload.isPending ? "Importing…" : "Import"}
            </Button>
          </div>
          {upload.isError && (
            <p role="alert" className="text-danger-text">
              {upload.error.message}
            </p>
          )}
          {report && (
            <p role="status">
              Imported {report.rows.toLocaleString()} rows:{" "}
              {report.matched.toLocaleString()} matched to people,{" "}
              {report.unmatched.toLocaleString()} unmatched,{" "}
              {report.removed.toLocaleString()} removed.
            </p>
          )}
        </form>
      )}

      <div className="flex flex-col gap-2">
        <h3 className="font-semibold">Unmatched rows</h3>
        <p className="text-small text-muted">
          These rows' emails match no one in Lumen, so nobody can read them.
          They are matched on the next import or sync once the person has an
          account. Only each row's key is kept, not the email.
        </p>
        {unmatched.isPending ? (
          <Skeleton className="h-16" />
        ) : rows.length === 0 ? (
          <p>Every row is matched to a person.</p>
        ) : (
          <Table aria-label="Unmatched rows">
            <TableHeader>
              <TableRow>
                <TableHead>Row key</TableHead>
                <TableHead>Last seen</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((row) => (
                <TableRow key={row.source_key}>
                  <TableCell>{row.source_key}</TableCell>
                  <TableCell>
                    {new Date(row.seen_at).toLocaleString()}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </div>

      <div className="flex flex-col gap-2">
        {confirming ? (
          <div className="flex flex-wrap items-center gap-2">
            <p>
              Delete {dataset.name} and its {dataset.records.toLocaleString()}{" "}
              records? This can't be undone.
            </p>
            <Button
              variant="danger"
              disabled={remove.isPending}
              onClick={() => remove.mutate()}
            >
              Delete
            </Button>
            <Button variant="secondary" onClick={() => setConfirming(false)}>
              Cancel
            </Button>
          </div>
        ) : (
          <div>
            <Button variant="danger" onClick={() => setConfirming(true)}>
              Delete this data set
            </Button>
          </div>
        )}
        {remove.isError && (
          <p role="alert" className="text-danger-text">
            {remove.error.message}
          </p>
        )}
      </div>
    </section>
  );
}
