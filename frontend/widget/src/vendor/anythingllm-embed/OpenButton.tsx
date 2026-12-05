// Ported from Mintplex-Labs/anythingllm-embed @ 6bedf1bda6f32d4232e4864e02db187ae96a0c60
//   src/components/OpenButton/index.jsx
// Original: Copyright (c) Mintplex Labs Inc., MIT License (see LICENSE in this folder).
// Changes: TypeScript; lucide icons instead of phosphor; Lumen's tokens (the accent colour
// unless `button-color` is set); a focus ring and a plain-language label.
import {
  Headset,
  MessageCircle,
  Plus,
  Search,
  Telescope,
  WandSparkles,
} from "lucide-react";

import type { ChatIcon } from "./settings";

const CHAT_ICONS: Record<ChatIcon, typeof Plus> = {
  plus: Plus,
  chatBubble: MessageCircle,
  support: Headset,
  search2: Telescope,
  search: Search,
  magic: WandSparkles,
};

export function OpenButton({
  icon,
  color,
  label,
  onOpen,
}: {
  icon: ChatIcon;
  color: string;
  label: string;
  onOpen: () => void;
}) {
  const Icon = CHAT_ICONS[icon];
  return (
    <button
      type="button"
      onClick={onOpen}
      aria-label={label}
      style={color ? { backgroundColor: color } : undefined}
      className="flex size-14 cursor-pointer items-center justify-center rounded-full border-none bg-accent text-accent-contrast shadow-popover hover:opacity-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
    >
      <Icon className="size-6" aria-hidden="true" />
    </button>
  );
}
