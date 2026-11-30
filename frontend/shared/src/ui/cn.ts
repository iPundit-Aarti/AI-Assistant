import { type ClassValue, clsx } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

// Teach tailwind-merge our type scale, so `text-small` (a size) and `text-muted`
// (a colour) are not treated as the same kind of class.
const merge = extendTailwindMerge({
  extend: {
    classGroups: {
      "font-size": [{ text: ["title", "heading", "body", "table", "small"] }],
    },
  },
});

/** Join class names, letting later Tailwind classes win over earlier ones. */
export function cn(...inputs: ClassValue[]): string {
  return merge(clsx(inputs));
}

/** The keyboard focus ring used by every interactive component. */
export const focusRing =
  "outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring";

/** Props of every component that renders into a portal (DESIGN §16.3). */
export interface PortalProps {
  /** Where to render the floating part; the widget passes an element inside its shadow root. */
  container?: HTMLElement | null;
}
