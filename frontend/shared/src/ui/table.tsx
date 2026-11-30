import { useVirtualizer } from "@tanstack/react-virtual";
import { type ComponentProps, type Key, type ReactNode, useRef } from "react";

import { cn, focusRing } from "./cn";

// --- Plain table parts (short tables) ------------------------------------------------------

export function Table({ className, ...props }: ComponentProps<"table">) {
  return (
    <table
      className={cn("w-full border-collapse text-table", className)}
      {...props}
    />
  );
}
export function TableHeader(props: ComponentProps<"thead">) {
  return <thead {...props} />;
}
export function TableBody(props: ComponentProps<"tbody">) {
  return <tbody {...props} />;
}
export function TableRow({ className, ...props }: ComponentProps<"tr">) {
  return (
    <tr
      className={cn(
        "border-b border-border last:border-0 hover:bg-surface-hover",
        className,
      )}
      {...props}
    />
  );
}
export function TableHead({ className, ...props }: ComponentProps<"th">) {
  return (
    <th
      scope="col"
      className={cn(
        "h-10 border-b border-border px-3 text-left font-medium text-muted",
        className,
      )}
      {...props}
    />
  );
}
export function TableCell({ className, ...props }: ComponentProps<"td">) {
  return <td className={cn("px-3 py-2", className)} {...props} />;
}
export function TableCaption({
  className,
  ...props
}: ComponentProps<"caption">) {
  return <caption className={cn("sr-only", className)} {...props} />;
}

// --- Virtual table (long lists: only the visible rows are in the page) ----------------------

export interface Column<Row> {
  key: string;
  header: ReactNode;
  cell: (row: Row) => ReactNode;
  width?: string;
}

export interface VirtualTableProps<Row> {
  /** Describes the table for screen readers. */
  caption: string;
  rows: Row[];
  columns: Column<Row>[];
  rowKey: (row: Row) => Key;
  /** Height of the scrolling area in pixels. */
  height?: number;
  rowHeight?: number;
  className?: string;
}

/** A table that renders only the rows in view, so 100k documents scroll smoothly. */
export function VirtualTable<Row>({
  caption,
  rows,
  columns,
  rowKey,
  height = 480,
  rowHeight = 40,
  className,
}: VirtualTableProps<Row>) {
  const scrollRef = useRef<HTMLDivElement>(null);
  // TanStack Virtual returns fresh functions on purpose; React Compiler skips this component.
  // eslint-disable-next-line react-hooks/incompatible-library
  const virtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => rowHeight,
    overscan: 8,
    initialRect: { width: 0, height },
  });
  const items = virtualizer.getVirtualItems();
  const before = items[0]?.start ?? 0;
  const after = virtualizer.getTotalSize() - (items.at(-1)?.end ?? 0);
  const spacer = (size: number) =>
    size > 0 && (
      <tr aria-hidden="true" style={{ height: size }}>
        <td colSpan={columns.length} />
      </tr>
    );

  return (
    <div
      ref={scrollRef}
      role="region"
      aria-label={caption}
      tabIndex={0}
      style={{ height }}
      className={cn(
        "overflow-auto rounded-card border border-border bg-surface-raised",
        focusRing,
        className,
      )}
    >
      <table
        className="w-full border-collapse text-table"
        aria-rowcount={rows.length + 1}
      >
        <caption className="sr-only">{caption}</caption>
        <thead className="sticky top-0 z-10 bg-surface-raised">
          <tr aria-rowindex={1}>
            {columns.map((column) => (
              <th
                key={column.key}
                scope="col"
                style={{ width: column.width }}
                className="h-10 border-b border-border px-3 text-left font-medium text-muted"
              >
                {column.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {spacer(before)}
          {items.map((item) => {
            const row = rows[item.index] as Row;
            return (
              <tr
                key={rowKey(row)}
                aria-rowindex={item.index + 2}
                style={{ height: rowHeight }}
                className="border-b border-border hover:bg-surface-hover"
              >
                {columns.map((column) => (
                  <td key={column.key} className="truncate px-3">
                    {column.cell(row)}
                  </td>
                ))}
              </tr>
            );
          })}
          {spacer(after)}
        </tbody>
      </table>
    </div>
  );
}
