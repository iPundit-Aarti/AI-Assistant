// Usage and cost (DESIGN §12): tokens and estimated cost per model, summed per UTC day.
// Costs come from LiteLLM's price list; calls to models it doesn't know (for example a
// custom Azure deployment name) are counted but not priced.
import {
  Label,
  Skeleton,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@lumen/shared";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { modelUsageQuery } from "../queries";

const SELECT =
  "min-h-10 rounded-control border border-border bg-surface px-3 py-2 text-text";

const dollars = (value: number) =>
  value.toLocaleString(undefined, {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: 2,
    maximumFractionDigits: value > 0 && value < 1 ? 4 : 2,
  });

export function UsageTab() {
  const [days, setDays] = useState(30);
  const usage = useQuery(modelUsageQuery(days));
  const data = usage.data;

  return (
    <div className="flex flex-col gap-6 pt-4">
      <div className="flex flex-col gap-1.5 self-start">
        <Label htmlFor="usage-days">Period</Label>
        <select
          id="usage-days"
          className={SELECT}
          value={days}
          onChange={(event) => setDays(Number(event.target.value))}
        >
          <option value={7}>Last 7 days</option>
          <option value={30}>Last 30 days</option>
          <option value={90}>Last 90 days</option>
          <option value={365}>Last 365 days</option>
        </select>
      </div>
      {usage.isPending ? (
        <Skeleton className="h-32" />
      ) : usage.isError ? (
        <p role="alert" className="text-danger-text">
          Usage could not be loaded: {usage.error.message}
        </p>
      ) : data && data.totals.length === 0 ? (
        <p className="text-muted">No AI model calls in this period.</p>
      ) : (
        data && (
          <>
            <p className="text-heading">
              Estimated cost since {data.since}:{" "}
              <strong>{dollars(data.cost_usd)}</strong>
            </p>
            {data.unpriced_calls > 0 && (
              <p className="text-small text-muted">
                {data.unpriced_calls.toLocaleString()} calls went to models
                without a known price and aren't included.
              </p>
            )}
            <Table aria-label="Usage per model">
              <TableHeader>
                <TableRow>
                  <TableHead>Model</TableHead>
                  <TableHead className="text-right">Calls</TableHead>
                  <TableHead className="text-right">Tokens in</TableHead>
                  <TableHead className="text-right">Tokens out</TableHead>
                  <TableHead className="text-right">Estimated cost</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {data.totals.map((total) => (
                  <TableRow key={total.model}>
                    <TableCell>
                      <code>{total.model}</code>
                    </TableCell>
                    <TableCell className="text-right">
                      {total.calls.toLocaleString()}
                    </TableCell>
                    <TableCell className="text-right">
                      {total.tokens_in.toLocaleString()}
                    </TableCell>
                    <TableCell className="text-right">
                      {total.tokens_out.toLocaleString()}
                    </TableCell>
                    <TableCell className="text-right">
                      {dollars(total.cost_usd)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            <Table aria-label="Usage per day">
              <TableHeader>
                <TableRow>
                  <TableHead>Day (UTC)</TableHead>
                  <TableHead>Model</TableHead>
                  <TableHead className="text-right">Calls</TableHead>
                  <TableHead className="text-right">Tokens</TableHead>
                  <TableHead className="text-right">Estimated cost</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {data.rows.map((row) => (
                  <TableRow key={`${row.day}-${row.model}`}>
                    <TableCell>{row.day}</TableCell>
                    <TableCell>
                      <code>{row.model}</code>
                    </TableCell>
                    <TableCell className="text-right">
                      {row.calls.toLocaleString()}
                    </TableCell>
                    <TableCell className="text-right">
                      {(row.tokens_in + row.tokens_out).toLocaleString()}
                    </TableCell>
                    <TableCell className="text-right">
                      {dollars(row.cost_usd)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </>
        )
      )}
    </div>
  );
}
