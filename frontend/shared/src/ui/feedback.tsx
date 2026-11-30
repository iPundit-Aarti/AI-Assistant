/* Status and feedback: Badge, StatusChip, Progress, Skeleton, EmptyState, Toast. */
import { type VariantProps, cva } from "class-variance-authority";
import {
  AlertTriangle,
  CheckCircle2,
  Circle,
  Info,
  Loader2,
  XCircle,
} from "lucide-react";
import { Progress as ProgressPrimitive } from "radix-ui";
import { type ComponentProps, type ReactNode, useId } from "react";
import { Toaster as Sonner, toast } from "sonner";

import { cn } from "./cn";

// --- Badge: a small label -------------------------------------------------------------------

const badgeVariants = cva(
  "inline-flex items-center gap-1 rounded-control px-2 py-0.5 text-small font-medium",
  {
    variants: {
      variant: {
        neutral: "bg-surface-sunken text-text",
        accent: "bg-accent-subtle text-accent-text",
        outline: "border border-border text-text",
      },
    },
    defaultVariants: { variant: "neutral" },
  },
);

export function Badge({
  className,
  variant,
  ...props
}: ComponentProps<"span"> & VariantProps<typeof badgeVariants>) {
  return (
    <span className={cn(badgeVariants({ variant }), className)} {...props} />
  );
}

// --- StatusChip: a state shown with an icon AND words (never colour alone) ------------------

const tones = {
  neutral: { icon: Circle, classes: "bg-surface-sunken text-muted" },
  info: { icon: Info, classes: "bg-accent-subtle text-accent-text" },
  working: { icon: Loader2, classes: "bg-accent-subtle text-accent-text" },
  success: {
    icon: CheckCircle2,
    classes: "bg-success-subtle text-success-text",
  },
  warning: {
    icon: AlertTriangle,
    classes: "bg-warning-subtle text-warning-text",
  },
  danger: { icon: XCircle, classes: "bg-danger-subtle text-danger-text" },
} as const;

export interface StatusChipProps extends ComponentProps<"span"> {
  tone?: keyof typeof tones;
  /** The words, like "Indexed" or "Held for review". Required: colour is never enough. */
  children: ReactNode;
}

export function StatusChip({
  tone = "neutral",
  className,
  children,
  ...props
}: StatusChipProps) {
  const { icon: Icon, classes } = tones[tone];
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-small font-medium",
        classes,
        className,
      )}
      {...props}
    >
      <Icon
        className={cn("size-3.5", tone === "working" && "animate-spin")}
        aria-hidden="true"
      />
      {children}
    </span>
  );
}

// --- Progress: a bar with words and a number --------------------------------------------

export interface ProgressProps {
  /** What is happening, in plain words ("Indexing documents"). */
  label: string;
  /** 0-100, or null while the amount is unknown. */
  value: number | null;
  className?: string;
}

export function Progress({ label, value, className }: ProgressProps) {
  const labelId = useId();
  return (
    <div className={cn("flex flex-col gap-1.5", className)}>
      <div className="flex justify-between text-small">
        <span id={labelId} className="text-text">
          {label}
        </span>
        <span className="text-muted">
          {value === null ? "In progress" : `${Math.round(value)}%`}
        </span>
      </div>
      <ProgressPrimitive.Root
        value={value}
        aria-labelledby={labelId}
        className="relative h-2 overflow-hidden rounded-full bg-surface-sunken"
      >
        <ProgressPrimitive.Indicator
          className={cn(
            "h-full bg-accent transition-transform",
            value === null && "w-1/3 animate-pulse",
          )}
          style={
            value === null
              ? undefined
              : { transform: `translateX(-${100 - value}%)` }
          }
        />
      </ProgressPrimitive.Root>
    </div>
  );
}

// --- Skeleton: a placeholder shape while content loads ------------------------------------

/** Decorative only: put a visible "Loading …" message near it, or `aria-busy` on the region. */
export function Skeleton({ className, ...props }: ComponentProps<"div">) {
  return (
    <div
      aria-hidden="true"
      className={cn(
        "animate-pulse rounded-control bg-surface-hover",
        className,
      )}
      {...props}
    />
  );
}

// --- EmptyState: says what is missing and what to do next ---------------------------------

export interface EmptyStateProps {
  title: string;
  description: ReactNode;
  /** The next step, usually a Button. */
  action?: ReactNode;
  icon?: ReactNode;
  className?: string;
}

export function EmptyState({
  title,
  description,
  action,
  icon,
  className,
}: EmptyStateProps) {
  return (
    <div
      className={cn(
        "flex flex-col items-center gap-3 rounded-card border border-dashed border-border px-6 py-10 text-center",
        className,
      )}
    >
      {icon && <div className="text-muted [&_svg]:size-5">{icon}</div>}
      <h2 className="text-heading font-semibold">{title}</h2>
      <p className="max-w-md text-muted">{description}</p>
      {action}
    </div>
  );
}

// --- Toast: short messages that come and go -----------------------------------------------

/** Put one `<Toaster />` near the root of the app (or inside the widget's shadow root). */
export function Toaster(props: ComponentProps<typeof Sonner>) {
  return (
    <Sonner
      position="bottom-right"
      toastOptions={{
        unstyled: true,
        classNames: {
          toast:
            "flex w-[356px] items-start gap-3 rounded-card border border-border bg-surface-raised p-4 text-body text-text shadow-popover",
          title: "font-medium",
          description: "text-small text-muted",
          actionButton:
            "rounded-control bg-accent px-2 py-1 text-small font-medium text-accent-contrast",
          cancelButton:
            "rounded-control px-2 py-1 text-small font-medium text-muted",
          error: "border-danger",
          success: "border-success",
          warning: "border-warning",
        },
      }}
      {...props}
    />
  );
}

export { toast };
