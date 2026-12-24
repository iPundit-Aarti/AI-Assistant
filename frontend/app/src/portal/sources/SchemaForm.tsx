// A form from a connector's JSON Schema (task 2.5: the Add source wizard is driven by
// each connector's settings schema). Handles what connector settings use: text, numbers,
// yes/no, a choice from a list, and lists of text. Secrets are always password fields.
import {
  Checkbox,
  Input,
  Label,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Textarea,
} from "@lumen/shared";
import { type ReactNode, useId, useState } from "react";
import { parseLines } from "./website";

interface Property {
  title?: string;
  description?: string;
  type?: string;
  enum?: string[];
  items?: { type?: string };
  anyOf?: Property[];
  default?: unknown;
  "x-enum-labels"?: string[];
}

export interface JsonSchema {
  properties?: Record<string, Property>;
  required?: string[];
}

type Values = Record<string, unknown>;

/** The fields of a schema (empty when it has none). */
export function SchemaForm({
  schema,
  values,
  onChange,
  secret = false,
}: {
  schema: JsonSchema;
  values: Values;
  onChange: (values: Values) => void;
  secret?: boolean;
}) {
  const required = new Set(schema.required ?? []);
  return (
    <>
      {Object.entries(schema.properties ?? {}).map(([name, property]) => (
        <Field
          key={name}
          name={name}
          property={plain(property)}
          value={values[name] ?? property.default}
          required={required.has(name)}
          secret={secret}
          onChange={(value) => onChange({ ...values, [name]: value })}
        />
      ))}
    </>
  );
}

/** `Optional[X]` arrives as `anyOf: [X, null]`: use X. */
function plain(property: Property): Property {
  const option = property.anyOf?.find((p) => p.type !== "null");
  return option
    ? { ...option, title: property.title, description: property.description }
    : property;
}

function Field({
  name,
  property,
  value,
  required,
  secret,
  onChange,
}: {
  name: string;
  property: Property;
  value: unknown;
  required: boolean;
  secret: boolean;
  onChange: (value: unknown) => void;
}) {
  const id = useId();
  const label = property.title ?? name;
  const help = property.description && (
    <p id={`${id}-help`} className="text-small text-muted">
      {property.description}
    </p>
  );
  const described = property.description ? `${id}-help` : undefined;

  if (property.type === "boolean") {
    return (
      <div className="flex items-start gap-2">
        <Checkbox
          id={id}
          checked={Boolean(value)}
          onCheckedChange={(checked) => onChange(checked === true)}
        />
        <div className="flex flex-col gap-1">
          <Label htmlFor={id}>{label}</Label>
          {help}
        </div>
      </div>
    );
  }
  if (property.enum) {
    return (
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={id}>{label}</Label>
        <Select
          value={typeof value === "string" ? value : undefined}
          onValueChange={onChange}
        >
          <SelectTrigger id={id} aria-describedby={described}>
            <SelectValue placeholder="Choose…" />
          </SelectTrigger>
          <SelectContent>
            {property.enum.map((option, index) => (
              <SelectItem key={option} value={option}>
                {property["x-enum-labels"]?.[index] ?? option}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {help}
      </div>
    );
  }
  if (property.type === "array" && property.items?.type !== "string") {
    // A list of objects (a search link's filters): edited as JSON.
    return (
      <JsonField
        id={id}
        label={label}
        described={described}
        value={value}
        onChange={onChange}
        help={help}
      />
    );
  }
  if (property.type === "array") {
    return (
      <ListField
        id={id}
        label={label}
        described={described}
        value={Array.isArray(value) ? (value as string[]) : []}
        onChange={onChange}
        help={help}
      />
    );
  }
  const numeric = property.type === "integer" || property.type === "number";
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      <Input
        id={id}
        type={secret ? "password" : numeric ? "number" : "text"}
        autoComplete={secret ? "new-password" : "off"}
        required={required}
        aria-describedby={described}
        value={value === undefined || value === null ? "" : String(value)}
        onChange={(event) => {
          const text = event.target.value;
          // An emptied field is "not set", never "" (an empty header name was refused).
          onChange(
            text.trim() === "" ? undefined : numeric ? Number(text) : text,
          );
        }}
      />
      {help}
    </div>
  );
}

/** A JSON list. Keeps what is typed; reports the list only while it is valid JSON. */
function JsonField({
  id,
  label,
  described,
  value,
  onChange,
  help,
}: {
  id: string;
  label: string;
  described?: string;
  value: unknown;
  onChange: (value: unknown) => void;
  help: ReactNode;
}) {
  const [text, setText] = useState(() =>
    Array.isArray(value) && value.length > 0
      ? JSON.stringify(value, null, 2)
      : "",
  );
  const [invalid, setInvalid] = useState(false);
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={id}>{label} (JSON list)</Label>
      <Textarea
        id={id}
        rows={8}
        className="font-mono"
        aria-describedby={described}
        aria-invalid={invalid}
        value={text}
        onChange={(event) => {
          const next = event.target.value;
          setText(next);
          if (next.trim() === "") {
            setInvalid(false);
            onChange(undefined);
            return;
          }
          try {
            const parsed: unknown = JSON.parse(next);
            const ok = Array.isArray(parsed);
            setInvalid(!ok);
            if (ok) onChange(parsed);
          } catch {
            setInvalid(true);
          }
        }}
      />
      {invalid && (
        <p className="text-small text-danger" role="alert">
          Not a valid JSON list yet.
        </p>
      )}
      {help}
    </div>
  );
}

/** One entry per line. Keeps what is typed (new lines, spaces) and reports the entries,
 * so Enter starts a new line instead of being removed at once. */
function ListField({
  id,
  label,
  described,
  value,
  onChange,
  help,
}: {
  id: string;
  label: string;
  described?: string;
  value: string[];
  onChange: (value: unknown) => void;
  help: ReactNode;
}) {
  const [text, setText] = useState(value.join("\n"));
  const joined = value.join("\n");
  const [seen, setSeen] = useState(joined);
  if (seen !== joined) {
    // Replaced from outside (another source type chosen): show the new entries.
    setSeen(joined);
    if (parseLines(text).join("\n") !== joined) setText(joined);
  }
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      <Textarea
        id={id}
        aria-describedby={described}
        value={text}
        onChange={(event) => {
          setText(event.target.value);
          onChange(parseLines(event.target.value));
        }}
      />
      <p className="text-small text-muted">One per line.</p>
      {help}
    </div>
  );
}
