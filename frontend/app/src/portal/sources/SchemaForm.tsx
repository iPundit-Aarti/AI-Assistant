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
import { useId } from "react";

interface Property {
  title?: string;
  description?: string;
  type?: string;
  enum?: string[];
  items?: { type?: string };
  anyOf?: Property[];
  default?: unknown;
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
            {property.enum.map((option) => (
              <SelectItem key={option} value={option}>
                {option}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {help}
      </div>
    );
  }
  if (property.type === "array") {
    return (
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={id}>{label}</Label>
        <Textarea
          id={id}
          aria-describedby={described}
          value={Array.isArray(value) ? value.join("\n") : ""}
          onChange={(event) =>
            onChange(
              event.target.value
                .split("\n")
                .map((s) => s.trim())
                .filter(Boolean),
            )
          }
        />
        <p className="text-small text-muted">One per line.</p>
        {help}
      </div>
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
          onChange(numeric ? (text === "" ? undefined : Number(text)) : text);
        }}
      />
      {help}
    </div>
  );
}
