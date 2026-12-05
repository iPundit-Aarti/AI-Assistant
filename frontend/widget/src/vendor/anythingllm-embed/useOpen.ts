// Ported from Mintplex-Labs/anythingllm-embed @ 6bedf1bda6f32d4232e4864e02db187ae96a0c60
//   src/hooks/useOpen.js
// Original: Copyright (c) Mintplex Labs Inc., MIT License (see LICENSE in this folder).
// Changes: TypeScript; one remembered state per widget (its widget-id); storage errors
// (blocked storage, private windows) are ignored; `onChange` lets the element fire its
// lumen-open and lumen-close events; `open-on-load` is read here instead of in an effect.
import { useCallback, useRef, useState } from "react";

const KEY_PREFIX = "lumen-chat-open:";

function remembered(key: string): boolean {
  try {
    return window.localStorage.getItem(key) === "1";
  } catch {
    return false;
  }
}

function remember(key: string, open: boolean): void {
  try {
    if (open) window.localStorage.setItem(key, "1");
    else window.localStorage.removeItem(key);
  } catch {
    // Storage may be blocked; the chat then just starts closed.
  }
}

/** Whether the chat window is open; remembered across page loads, like the original. */
export function useOpen(
  widgetId: string | null,
  openOnLoad: boolean,
  onChange?: (open: boolean) => void,
): { isOpen: boolean; setOpen: (open: boolean) => void } {
  const key = KEY_PREFIX + (widgetId ?? "default");
  const [isOpen, setIsOpen] = useState(() => openOnLoad || remembered(key));
  const current = useRef(isOpen);
  const setOpen = useCallback(
    (open: boolean) => {
      remember(key, open);
      if (current.current === open) return;
      current.current = open;
      setIsOpen(open);
      onChange?.(open);
    },
    [key, onChange],
  );
  return { isOpen, setOpen };
}
