import { Label as LabelPrimitive } from "radix-ui";
import type { ComponentProps } from "react";

import { cn, focusRing } from "./cn";

const fieldClasses = [
  "w-full rounded-control border border-border-control bg-surface-raised px-3 text-body text-text",
  "placeholder:text-muted disabled:cursor-not-allowed disabled:opacity-50",
  "aria-invalid:border-danger",
  focusRing,
];

/** A one-line text input. Pair it with a `Label` (htmlFor / id). */
export function Input({ className, ...props }: ComponentProps<"input">) {
  return <input className={cn(fieldClasses, "h-9", className)} {...props} />;
}

/** A multi-line text input. */
export function Textarea({ className, ...props }: ComponentProps<"textarea">) {
  return (
    <textarea
      className={cn(fieldClasses, "min-h-20 py-2", className)}
      {...props}
    />
  );
}

/** A form label; clicking it focuses or toggles its control. */
export function Label({
  className,
  ...props
}: ComponentProps<typeof LabelPrimitive.Root>) {
  return (
    <LabelPrimitive.Root
      className={cn("text-small font-medium text-text select-none", className)}
      {...props}
    />
  );
}
