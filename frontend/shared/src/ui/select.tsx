import { Command } from "cmdk";
import { Check, ChevronDown } from "lucide-react";
import { Select as SelectPrimitive } from "radix-ui";
import { type ComponentProps, type ReactNode, useId, useState } from "react";

import { type PortalProps, cn, focusRing } from "./cn";
import { Popover, PopoverContent, PopoverTrigger } from "./overlays";

const triggerClasses = cn(
  "flex h-9 w-full items-center justify-between gap-2 rounded-control border border-border-control bg-surface-raised px-3 text-body text-text",
  "disabled:cursor-not-allowed disabled:opacity-50 data-[placeholder]:text-muted [&>span]:truncate",
  focusRing,
);
const optionBase =
  "relative flex cursor-default items-center gap-2 rounded-control py-1.5 pr-8 pl-2 text-body outline-none select-none";
// Radix marks a disabled option with a bare data-disabled attribute...
const optionClasses = `${optionBase} data-[highlighted]:bg-surface-hover data-[disabled]:opacity-50`;
// ...while cmdk sets data-disabled="false" on every option, so match the value.
const commandOptionClasses = `${optionBase} data-[selected=true]:bg-surface-hover data-[disabled=true]:opacity-50`;

// --- Select: pick one of a short, fixed list ---------------------------------------------

export const Select = SelectPrimitive.Root;
export const SelectValue = SelectPrimitive.Value;
export const SelectGroup = SelectPrimitive.Group;

export function SelectTrigger({
  className,
  children,
  ...props
}: ComponentProps<typeof SelectPrimitive.Trigger>) {
  return (
    <SelectPrimitive.Trigger
      className={cn(triggerClasses, className)}
      {...props}
    >
      {children}
      <SelectPrimitive.Icon>
        <ChevronDown className="size-4 text-muted" aria-hidden="true" />
      </SelectPrimitive.Icon>
    </SelectPrimitive.Trigger>
  );
}

export function SelectContent({
  container,
  className,
  children,
  position = "popper",
  ...props
}: ComponentProps<typeof SelectPrimitive.Content> & PortalProps) {
  return (
    <SelectPrimitive.Portal container={container}>
      <SelectPrimitive.Content
        position={position}
        sideOffset={6}
        className={cn(
          "z-50 max-h-80 min-w-[var(--radix-select-trigger-width)] overflow-hidden rounded-card border border-border bg-surface-raised text-text shadow-popover animate-fade-in",
          className,
        )}
        {...props}
      >
        <SelectPrimitive.Viewport className="p-1">
          {children}
        </SelectPrimitive.Viewport>
      </SelectPrimitive.Content>
    </SelectPrimitive.Portal>
  );
}

export function SelectItem({
  className,
  children,
  ...props
}: ComponentProps<typeof SelectPrimitive.Item>) {
  return (
    <SelectPrimitive.Item className={cn(optionClasses, className)} {...props}>
      <SelectPrimitive.ItemText>{children}</SelectPrimitive.ItemText>
      <SelectPrimitive.ItemIndicator className="absolute right-2">
        <Check className="size-4" aria-hidden="true" />
      </SelectPrimitive.ItemIndicator>
    </SelectPrimitive.Item>
  );
}

// --- Combobox: pick one of a long list, with search ----------------------------------------

export interface ComboboxOption {
  value: string;
  label: string;
}

export interface ComboboxProps extends PortalProps {
  /** Accessible name of the control (also used when nothing is selected). */
  label: string;
  options: ComboboxOption[];
  value?: string;
  defaultValue?: string;
  onValueChange?: (value: string) => void;
  placeholder?: string;
  searchPlaceholder?: string;
  emptyText?: ReactNode;
  defaultOpen?: boolean;
  disabled?: boolean;
  id?: string;
  className?: string;
}

/** A searchable single choice (for example a user or a group). */
export function Combobox({
  label,
  options,
  value,
  defaultValue,
  onValueChange,
  placeholder = "Choose…",
  searchPlaceholder = "Search…",
  emptyText = "Nothing matches your search.",
  defaultOpen = false,
  disabled,
  container,
  id,
  className,
}: ComboboxProps) {
  const [open, setOpen] = useState(defaultOpen);
  const [inner, setInner] = useState(defaultValue);
  const listId = useId();
  const selected = options.find((option) => option.value === (value ?? inner));

  function choose(next: string) {
    setInner(next);
    onValueChange?.(next);
    setOpen(false);
  }

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger
        id={id}
        role="combobox"
        aria-label={label}
        aria-expanded={open}
        aria-controls={listId}
        disabled={disabled}
        data-placeholder={selected ? undefined : ""}
        className={cn(triggerClasses, className)}
      >
        <span>{selected?.label ?? placeholder}</span>
        <ChevronDown className="size-4 text-muted" aria-hidden="true" />
      </PopoverTrigger>
      <PopoverContent
        container={container}
        aria-label={label}
        className="w-[var(--radix-popover-trigger-width)] p-0"
      >
        <Command label={label}>
          <Command.Input
            placeholder={searchPlaceholder}
            className="h-9 w-full border-b border-border bg-transparent px-3 text-body outline-none placeholder:text-muted"
          />
          <Command.List id={listId} className="max-h-64 overflow-y-auto p-1">
            <Command.Empty className="px-2 py-3 text-small text-muted">
              {emptyText}
            </Command.Empty>
            {options.map((option) => (
              <Command.Item
                key={option.value}
                value={option.label}
                onSelect={() => choose(option.value)}
                className={commandOptionClasses}
              >
                {option.label}
                {option.value === selected?.value && (
                  <Check
                    className="absolute right-2 size-4"
                    aria-hidden="true"
                  />
                )}
              </Command.Item>
            ))}
          </Command.List>
        </Command>
      </PopoverContent>
    </Popover>
  );
}
